from __future__ import annotations

import gc
import importlib.util
import io
import os
import secrets
import sys
import threading
from pathlib import Path
from threading import Timer

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None
try:
    import soundfile as sf
except ImportError:  # pragma: no cover
    sf = None
try:
    import torch
except ImportError:  # pragma: no cover - exercised by the lightweight contract runner
    torch = None
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field


DEFAULT_INSTRUCTION = (
    "你是一位冷静、清晰、可信赖的中文科技讲解者。全程保持一致音色、稳定中等音量和克制情绪。"
    "语速中等偏快，节奏紧凑，停顿短而自然；关键词仅轻微重读，响度和音高变化保持小幅，句尾平稳收束。"
)
MODEL_PATH = Path(os.environ.get("COSYVOICE3_MODEL_PATH", "models/cosyvoice3/modelscope")).resolve()
SOURCE_PATH = Path(os.environ.get("COSYVOICE3_SOURCE_PATH", "tools/cosyvoice3-wsl/source")).resolve()
PROMPT_WAV = Path(os.environ.get("COSYVOICE3_PROMPT_WAV", "tools/cosyvoice3-wsl/source/asset/zero_shot_prompt.wav")).resolve()
MODEL_ID = os.environ.get("COSYVOICE3_MODEL_ID", "cosyvoice3")
DEFAULT_SPEED = float(os.environ.get("COSYVOICE3_SPEED", "1.08"))
DEFAULT_SEED = int(os.environ.get("COSYVOICE3_SEED", "1986"))
KEEP_MODEL_LOADED = os.environ.get("COSYVOICE3_KEEP_MODEL_LOADED", "1") == "1"
CONTROL_TOKEN = os.environ.get("COSYVOICE3_CONTROL_TOKEN", "")
PID_FILE = os.environ.get("COSYVOICE3_PID_FILE", "")

_model = None
_seed_function = None
_load_error: str | None = None
_model_lock = threading.RLock()


class SpeechRequest(BaseModel):
    model: str | None = None
    voice: str | None = None
    input: str = Field(min_length=1, max_length=5000)
    instruct: str | None = None
    response_format: str = "wav"
    speed: float | None = Field(default=None, ge=0.5, le=2.0)
    seed: int = Field(default=DEFAULT_SEED, ge=0, le=100_000_000)


def _write_runtime_pid() -> None:
    if not PID_FILE:
        return
    path = Path(PID_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()), encoding="ascii")


def get_model():
    global _model, _seed_function, _load_error
    if _model is not None:
        return _model
    with _model_lock:
        if _model is not None:
            return _model
        missing = [path for path in (MODEL_PATH, SOURCE_PATH, PROMPT_WAV) if not path.exists()]
        if missing:
            raise RuntimeError(f"CosyVoice3 asset missing: {missing[0]}")
        for candidate in (SOURCE_PATH, SOURCE_PATH / "third_party" / "Matcha-TTS"):
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
        if importlib.util.find_spec("cosyvoice") is None:
            raise RuntimeError("cosyvoice runtime dependency is unavailable")
        try:
            from cosyvoice.cli.cosyvoice import AutoModel
            from cosyvoice.utils.common import set_all_random_seed

            _model = AutoModel(model_dir=str(MODEL_PATH), fp16=bool(torch is not None and torch.cuda.is_available()))
            _seed_function = set_all_random_seed
            _load_error = None
            return _model
        except Exception as exc:
            _load_error = str(exc)
            raise


def release_model() -> None:
    global _model, _seed_function
    with _model_lock:
        _model = None
        _seed_function = None
        gc.collect()
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()


def schedule_shutdown() -> None:
    timer = Timer(0.2, os._exit, args=(0,))
    timer.daemon = True
    timer.start()


_write_runtime_pid()
app = FastAPI(title="Local CosyVoice3 OpenAI-compatible TTS")


@app.get("/health")
def health() -> dict[str, object]:
    source_ready = SOURCE_PATH.is_dir() and (SOURCE_PATH / "cosyvoice").is_dir()
    runtime_ready = MODEL_PATH.is_dir() and PROMPT_WAV.is_file() and source_ready
    return {
        "status": "ok" if runtime_ready else "degraded",
        "service": "cosyvoice3",
        "model": MODEL_ID,
        "model_path": str(MODEL_PATH),
        "source_path": str(SOURCE_PATH),
        "prompt_wav": str(PROMPT_WAV),
        "cuda": bool(torch is not None and torch.cuda.is_available()),
        "loaded": _model is not None,
        "default_speed": DEFAULT_SPEED,
        "default_seed": DEFAULT_SEED,
        "keep_model_loaded": KEEP_MODEL_LOADED,
        "error": _load_error,
    }


@app.get("/v1/models")
def models() -> dict[str, object]:
    return {"object": "list", "data": [{"id": MODEL_ID, "object": "model", "owned_by": "local"}]}


@app.post("/internal/shutdown", include_in_schema=False)
def shutdown(x_local_model_control: str | None = Header(default=None)) -> dict[str, str]:
    if not CONTROL_TOKEN or not x_local_model_control or not secrets.compare_digest(CONTROL_TOKEN, x_local_model_control):
        raise HTTPException(status_code=403, detail="Invalid local model control token")
    schedule_shutdown()
    return {"status": "stopping", "service": "cosyvoice3"}


@app.post("/v1/audio/speech")
def speech(request: SpeechRequest) -> Response:
    global _load_error
    if not request.input.strip():
        raise HTTPException(status_code=422, detail="input must not be empty")
    if request.model not in {None, "", MODEL_ID}:
        raise HTTPException(status_code=422, detail="unknown TTS model")
    if request.response_format.lower() not in {"wav", "wave"}:
        raise HTTPException(status_code=422, detail="only wav response_format is supported")
    speed = request.speed if request.speed is not None else DEFAULT_SPEED
    instruction = (request.instruct or DEFAULT_INSTRUCTION).strip()
    if not instruction.endswith("<|endofprompt|>"):
        instruction = "You are a helpful assistant. " + instruction + "<|endofprompt|>"
    model = None
    try:
        if torch is None or np is None or sf is None:
            raise RuntimeError("CosyVoice3 runtime dependencies are unavailable")
        chunks = []
        with _model_lock, torch.inference_mode():
            model = get_model()
            assert _seed_function is not None
            _seed_function(request.seed)
            for output in model.inference_instruct2(request.input, instruction, str(PROMPT_WAV), stream=False, speed=speed):
                chunks.append(output["tts_speech"].cpu())
        if not chunks:
            raise RuntimeError("CosyVoice3 returned no audio")
        samples = torch.cat(chunks, dim=1).numpy().squeeze().astype(np.float32)
        buffer = io.BytesIO()
        sf.write(buffer, samples, int(model.sample_rate), format="WAV", subtype="PCM_16")
        _load_error = None
        return Response(content=buffer.getvalue(), media_type="audio/wav", headers={"X-TTS-Seed": str(request.seed), "X-TTS-Speed": str(speed)})
    except HTTPException:
        raise
    except Exception as exc:
        _load_error = str(exc)
        raise HTTPException(status_code=503, detail=f"CosyVoice3 inference failed: {exc}") from exc
    finally:
        if not KEEP_MODEL_LOADED:
            model = None
            release_model()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("COSYVOICE3_PORT", "9882")))
