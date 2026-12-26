from __future__ import annotations

import io
import os
import gc
import secrets
from contextlib import nullcontext
from pathlib import Path
from threading import RLock, Timer

try:
    import numpy as np
    import soundfile as sf
    import torch
except ImportError:
    np = None
    sf = None
    torch = None
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = (ROOT / "data").resolve()
DEFAULT_MODEL = ROOT / "models" / "qwen3-tts" / "Qwen3-TTS-12Hz-1___7B-CustomVoice"
DEFAULT_BASE_MODEL = ROOT / "models" / "qwen3-tts" / "Qwen3-TTS-12Hz-1.7B-Base"
MODEL_PATH = Path(os.environ.get("QWEN_TTS_MODEL_PATH", str(DEFAULT_MODEL))).resolve()
BASE_MODEL_PATH = Path(os.environ.get("QWEN_TTS_BASE_MODEL_PATH", str(DEFAULT_BASE_MODEL))).resolve()
CUDA_AVAILABLE = bool(torch is not None and torch.cuda.is_available())
DEVICE = os.environ.get("QWEN_TTS_DEVICE", "cuda" if CUDA_AVAILABLE else "cpu")
DTYPE = (torch.float16 if DEVICE.startswith("cuda") else torch.float32) if torch is not None else None
UNLOAD_AFTER_REQUEST = os.environ.get(
    "QWEN_TTS_UNLOAD_AFTER_REQUEST", "1" if DEVICE.startswith("cuda") else "0"
).strip().lower() not in {"0", "false", "no"}
app = FastAPI(title="Qwen3-TTS local", version="1.0.0")
WEBUI_ENABLED = os.environ.get("QWEN_TTS_ENABLE_WEBUI", "0").strip().lower() not in {"0", "false", "no"}
WEBUI_AVAILABLE = False
WEBUI_ERROR: str | None = None
CONTROL_TOKEN = os.environ.get("QWEN_TTS_CONTROL_TOKEN", "")
_model = None
_base_model = None
_load_error: str | None = None
_model_lock = RLock()


def write_runtime_pid(value: str | None, data_root: Path = DATA_ROOT) -> Path | None:
    if not value:
        return None
    root = data_root.resolve()
    candidate = Path(value).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise RuntimeError("QWEN_TTS_PID_FILE must be inside the local-llm data directory") from exc
    root.mkdir(parents=True, exist_ok=True)
    candidate.write_text(str(os.getpid()), encoding="ascii")
    return candidate


RUNTIME_PID_FILE = write_runtime_pid(os.environ.get("QWEN_TTS_PID_FILE"))


def schedule_shutdown() -> None:
    timer = Timer(0.2, os._exit, args=(0,))
    timer.daemon = True
    timer.start()


@app.post("/internal/shutdown", include_in_schema=False)
def shutdown(x_local_model_control: str | None = Header(default=None)) -> dict[str, str]:
    if not CONTROL_TOKEN or not x_local_model_control or not secrets.compare_digest(
        CONTROL_TOKEN, x_local_model_control
    ):
        raise HTTPException(status_code=403, detail="Invalid local model control token")
    schedule_shutdown()
    return {"status": "stopping", "service": "qwen3-tts"}


class SpeechRequest(BaseModel):
    model: str = "Qwen3-TTS-12Hz-1.7B-CustomVoice"
    voice: str = "Vivian"
    input: str = Field(min_length=1, max_length=12000)
    response_format: str = "wav"
    language: str = "Chinese"
    instruct: str | None = Field(default=None, max_length=2000)

def get_model():
    global _model, _load_error
    if _model is not None:
        return _model
    with _model_lock:
        if _model is not None:
            return _model
        if _base_model is not None:
            release_model("base")
        if not MODEL_PATH.is_dir():
            _load_error = f"model directory not found: {MODEL_PATH}"
            raise RuntimeError(_load_error)
        if torch is None:
            _load_error = "PyTorch and Qwen3-TTS runtime dependencies are unavailable"
            raise RuntimeError(_load_error)
        if DEVICE.startswith("cuda") and not CUDA_AVAILABLE:
            _load_error = "CUDA was requested but is unavailable in the Qwen3-TTS runtime"
            raise RuntimeError(_load_error)
        try:
            from qwen_tts import Qwen3TTSModel
            kwargs = {"dtype": DTYPE}
            if DEVICE.startswith("cuda"):
                kwargs["device_map"] = DEVICE
            _model = Qwen3TTSModel.from_pretrained(str(MODEL_PATH), **kwargs)
            _load_error = None
            return _model
        except Exception as exc:
            _load_error = str(exc)
            raise


def get_base_model():
    global _base_model, _load_error
    if _base_model is not None:
        return _base_model
    with _model_lock:
        if _base_model is not None:
            return _base_model
        if _model is not None:
            release_model("custom_voice")
        if not BASE_MODEL_PATH.is_dir():
            _load_error = f"base model directory not found: {BASE_MODEL_PATH}"
            raise RuntimeError(_load_error)
        if torch is None:
            _load_error = "PyTorch and Qwen3-TTS runtime dependencies are unavailable"
            raise RuntimeError(_load_error)
        if DEVICE.startswith("cuda") and not CUDA_AVAILABLE:
            _load_error = "CUDA was requested but is unavailable in the Qwen3-TTS runtime"
            raise RuntimeError(_load_error)
        try:
            from qwen_tts import Qwen3TTSModel
            kwargs = {"dtype": DTYPE}
            if DEVICE.startswith("cuda"):
                kwargs["device_map"] = DEVICE
            _base_model = Qwen3TTSModel.from_pretrained(str(BASE_MODEL_PATH), **kwargs)
            _load_error = None
            return _base_model
        except Exception as exc:
            _load_error = str(exc)
            raise


def release_model(model_type: str = "custom_voice") -> None:
    global _model, _base_model
    with _model_lock:
        if model_type == "base":
            _base_model = None
        else:
            _model = None
        if torch is not None and DEVICE.startswith("cuda") and CUDA_AVAILABLE:
            gc.collect()
            torch.cuda.empty_cache()

@app.get("/health")
def health() -> dict[str, object]:
    runtime_ready = (
        MODEL_PATH.is_dir()
        and torch is not None
        and np is not None
        and sf is not None
        and (not DEVICE.startswith("cuda") or CUDA_AVAILABLE)
    )
    return {
        "status": "ok" if runtime_ready else "degraded",
        "service": "qwen3-tts",
        "model_path": str(MODEL_PATH),
        "base_model_path": str(BASE_MODEL_PATH),
        "base_model_available": BASE_MODEL_PATH.is_dir(),
        "device": DEVICE,
        "dtype": str(DTYPE).removeprefix("torch.") if DTYPE is not None else None,
        "torch": torch.__version__ if torch is not None else None,
        "cuda_runtime": torch.version.cuda if torch is not None else None,
        "cuda_available": CUDA_AVAILABLE,
        "loaded": _model is not None,
        "unload_after_request": UNLOAD_AFTER_REQUEST,
        "error": _load_error,
    }

@app.get("/v1/models")
def models() -> dict[str, object]:
    return {"object": "list", "data": [
        {"id": "Qwen3-TTS-12Hz-1.7B-CustomVoice", "object": "model", "owned_by": "local"},
        {"id": "Qwen3-TTS-12Hz-1.7B-Base", "object": "model", "owned_by": "local"},
    ]}

@app.post("/v1/audio/speech")
@app.post("/audio/speech")
def speech(payload: SpeechRequest) -> Response:
    global _load_error
    if payload.response_format.lower() not in {"wav", "wave"}:
        raise HTTPException(status_code=422, detail="local service currently supports wav only")
    model = None
    wavs = None
    try:
        if torch is None or np is None or sf is None:
            raise RuntimeError("Qwen3-TTS runtime dependencies are unavailable")
        inference_context = torch.inference_mode() if torch is not None else nullcontext()
        with _model_lock, inference_context:
            model = get_model()
            wavs, sample_rate = model.generate_custom_voice(
                text=payload.input,
                language=payload.language,
                speaker=payload.voice,
                instruct=(payload.instruct or "").strip() or None,
                non_streaming_mode=True,
                do_sample=False,
            )
            buffer = io.BytesIO()
            sf.write(buffer, np.asarray(wavs[0], dtype=np.float32), sample_rate, format="WAV", subtype="PCM_16")
            audio = buffer.getvalue()
        _load_error = None
        return Response(content=audio, media_type="audio/wav")
    except ValueError as exc:
        _load_error = str(exc)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        _load_error = str(exc)
        raise HTTPException(status_code=503, detail=f"TTS inference failed: {exc}") from exc
    finally:
        if UNLOAD_AFTER_REQUEST:
            model = None
            wavs = None
            release_model()


def _audio_to_tuple(value):
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("path") or value.get("name") or value.get("data")
    if isinstance(value, (str, Path)):
        if sf is None:
            return None
        audio, sample_rate = sf.read(str(value), dtype="float32")
        return np.asarray(audio), int(sample_rate)
    if isinstance(value, tuple) and len(value) == 2:
        sample_rate, audio = value
        if isinstance(sample_rate, (int, float)):
            return np.asarray(audio), int(sample_rate)
        return np.asarray(sample_rate), int(audio)
    return None


def clone_speech(ref_audio, ref_text: str | None, use_xvec: bool, text: str, language: str):
    if not text or not text.strip():
        raise ValueError("Target text is required")
    if not use_xvec and not ref_text:
        raise ValueError("Reference text is required unless x-vector only is enabled")
    audio_tuple = _audio_to_tuple(ref_audio)
    if audio_tuple is None:
        raise ValueError("Reference audio is required")
    if torch is None or np is None or sf is None:
        raise RuntimeError("Qwen3-TTS runtime dependencies are unavailable")
    model = None
    wavs = None
    try:
        inference_context = torch.inference_mode()
        with _model_lock, inference_context:
            model = get_base_model()
            wavs, sample_rate = model.generate_voice_clone(
                text=text.strip(),
                language=(language or "Auto").strip() or "Auto",
                ref_audio=audio_tuple,
                ref_text=(ref_text.strip() if ref_text else None),
                x_vector_only_mode=bool(use_xvec),
            )
            buffer = io.BytesIO()
            sf.write(buffer, np.asarray(wavs[0], dtype=np.float32), sample_rate, format="WAV", subtype="PCM_16")
            return buffer.getvalue()
    finally:
        if UNLOAD_AFTER_REQUEST:
            model = None
            wavs = None
            release_model("base")


def _languages(gr):  # pragma: no cover - covered by HTTP smoke against mounted Gradio apps
    return gr.Dropdown(
        label="Language",
        choices=[
            "Auto", "Chinese", "English", "Japanese", "Korean", "German",
            "French", "Russian", "Portuguese", "Spanish", "Italian",
        ],
        value="Chinese",
    )


CUSTOM_VOICE_SPEAKER_CHOICES = [
    ("Vivian · 明亮年轻女声", "Vivian"),
    ("Serena · 温柔年轻女声", "Serena"),
    ("Uncle_Fu · 低沉醇厚男声", "Uncle_Fu"),
    ("Dylan · 北京方言", "Dylan"),
    ("Eric · 四川/成都方言", "Eric"),
    ("Ryan · 英语男声", "Ryan"),
    ("Aiden · 美式英语男声", "Aiden"),
    ("Ono_Anna · 日语女声", "Ono_Anna"),
    ("Sohee · 韩语女声", "Sohee"),
]


def build_synthesis_webui():  # pragma: no cover - covered by HTTP smoke against mounted Gradio apps
    import gradio as gr

    def synthesize(text: str, voice: str, language: str, instruct: str):
        if not text or not text.strip():
            raise gr.Error("Text is required")
        payload = SpeechRequest(
            input=text.strip(),
            voice=(voice or "Vivian").strip() or "Vivian",
            language=(language or "Chinese").strip() or "Chinese",
            instruct=(instruct or "").strip() or None,
        )
        response = speech(payload)
        if sf is None:
            raise gr.Error("soundfile is unavailable")
        wav, sample_rate = sf.read(io.BytesIO(response.body), dtype="float32")
        return int(sample_rate), wav

    with gr.Blocks(title="Qwen3-TTS 合成") as demo:
        gr.Markdown("# Qwen3-TTS 音色合成\n使用 CustomVoice 模型生成语音。克隆请打开 /clone。")
        text = gr.Textbox(label="Text", lines=5, placeholder="Enter text to synthesize")
        with gr.Row():
            voice = gr.Dropdown(label="Speaker / 音色", choices=CUSTOM_VOICE_SPEAKER_CHOICES, value="Vivian")
            language = _languages(gr)
        instruct = gr.Textbox(label="Instruction / 控制指令（可选）", lines=2, placeholder="例如：用成都方言、温柔的语气说")
        generate = gr.Button("Generate", variant="primary")
        audio = gr.Audio(label="Output", type="numpy")
        generate.click(synthesize, inputs=[text, voice, language, instruct], outputs=audio)
    return demo


def build_clone_webui():  # pragma: no cover - covered by HTTP smoke against mounted Gradio apps
    import gradio as gr

    def clone(ref_audio, ref_text: str, use_xvec: bool, text: str, language: str):
        try:
            audio = clone_speech(ref_audio, ref_text, use_xvec, text, language)
            wav, sample_rate = sf.read(io.BytesIO(audio), dtype="float32")
            return int(sample_rate), wav
        except ValueError as exc:
            raise gr.Error(str(exc)) from exc
        except Exception as exc:
            raise gr.Error(f"Voice clone failed: {exc}") from exc

    with gr.Blocks(title="Qwen3-TTS 克隆") as demo:
        gr.Markdown("# Qwen3-TTS 音色克隆\n上传约 3 秒清晰参考音频，使用 Base 模型克隆音色。")
        with gr.Row():
            with gr.Column():
                ref_audio = gr.Audio(label="Reference Audio / 参考音频", type="numpy")
                ref_text = gr.Textbox(label="Reference Text / 参考文本", lines=2)
                use_xvec = gr.Checkbox(label="仅使用 x-vector（无需参考文本，效果较弱）", value=False)
            with gr.Column():
                text = gr.Textbox(label="Target Text / 待合成文本", lines=5)
                language = _languages(gr)
                generate = gr.Button("开始克隆", variant="primary")
                output = gr.Audio(label="Output / 输出", type="numpy")
        generate.click(clone, inputs=[ref_audio, ref_text, use_xvec, text, language], outputs=output)
    return demo


def attach_webui() -> None:  # pragma: no cover - optional dependency and HTTP smoke boundary
    global app, WEBUI_AVAILABLE, WEBUI_ERROR
    if not WEBUI_ENABLED:
        return
    try:
        import gradio as gr

        app = gr.mount_gradio_app(app, build_synthesis_webui(), path="/synthesis")
        app = gr.mount_gradio_app(app, build_clone_webui(), path="/clone")
        WEBUI_AVAILABLE = True
    except Exception as exc:  # keep the API usable if optional UI dependencies fail
        WEBUI_ERROR = str(exc)


attach_webui()


@app.get("/", include_in_schema=False)
def webui_index():  # pragma: no cover - covered by HTTP smoke against the running service
    if WEBUI_AVAILABLE:
        return HTMLResponse(
            '<!doctype html><meta charset="utf-8"><title>Qwen3-TTS</title>'
            '<h1>Qwen3-TTS</h1><p><a href="/synthesis/">音色合成 WebUI</a></p>'
            '<p><a href="/clone/">音色克隆 WebUI</a></p>'
        )
    return {"service": "qwen3-tts", "webui": False}
