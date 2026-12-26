from __future__ import annotations

import gc
import importlib.util
import io
import os
import random
import secrets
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
    "一位年轻、清晰、自然的中文科技讲解者，语速中等偏快，节奏利落、有动感，"
    "重点自然加强，整体音量稳定，不喊叫，不使用播音腔。"
)
MODEL_PATH = Path(os.environ.get("VOXCPM2_MODEL_PATH", "models/voxcpm2/modelscope")).resolve()
MODEL_ID = os.environ.get("VOXCPM2_MODEL_ID", "voxcpm2")
DEFAULT_SEED = int(os.environ.get("VOXCPM2_SEED", "1986"))
KEEP_MODEL_LOADED = os.environ.get("VOXCPM2_KEEP_MODEL_LOADED", "1") == "1"
CONTROL_TOKEN = os.environ.get("VOXCPM2_CONTROL_TOKEN", "")
PID_FILE = os.environ.get("VOXCPM2_PID_FILE", "")

_model = None
_sample_rate: int | None = None
_load_error: str | None = None
_model_lock = threading.RLock()


class SpeechRequest(BaseModel):
    model: str | None = None
    voice: str | None = None
    input: str = Field(min_length=1, max_length=5000)
    instruct: str | None = None
    response_format: str = "wav"
    seed: int = Field(default=DEFAULT_SEED, ge=0, le=100_000_000)
    speed: float | None = None


def _write_runtime_pid() -> None:
    if not PID_FILE:
        return
    path = Path(PID_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()), encoding="ascii")


def _set_seed(seed: int) -> None:
    if np is None or torch is None:
        raise RuntimeError("VoxCPM2 runtime dependencies are unavailable")
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def get_model():
    global _model, _sample_rate, _load_error
    if _model is not None:
        return _model
    with _model_lock:
        if _model is not None:
            return _model
        if not MODEL_PATH.is_dir():
            raise RuntimeError(f"model directory not found: {MODEL_PATH}")
        if torch is None or np is None or sf is None or importlib.util.find_spec("voxcpm") is None:
            raise RuntimeError("voxcpm runtime dependency is unavailable")
        try:
            from voxcpm import VoxCPM

            _model = VoxCPM.from_pretrained(str(MODEL_PATH), load_denoiser=False, local_files_only=True)
            _sample_rate = int(_model.tts_model.sample_rate)
            _load_error = None
            return _model
        except Exception as exc:
            _load_error = str(exc)
            raise


def release_model() -> None:
    global _model, _sample_rate
    with _model_lock:
        _model = None
        _sample_rate = None
        gc.collect()
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()


def schedule_shutdown() -> None:
    timer = Timer(0.2, os._exit, args=(0,))
    timer.daemon = True
    timer.start()


_write_runtime_pid()
app = FastAPI(title="Local VoxCPM2 OpenAI-compatible TTS")


@app.get("/health")
def health() -> dict[str, object]:
    dependency_ready = torch is not None and np is not None and sf is not None and importlib.util.find_spec("voxcpm") is not None
    runtime_ready = MODEL_PATH.is_dir() and dependency_ready
    return {
        "status": "ok" if runtime_ready else "degraded",
        "service": "voxcpm2",
        "model": MODEL_ID,
        "model_path": str(MODEL_PATH),
        "cuda": bool(torch is not None and torch.cuda.is_available()),
        "loaded": _model is not None,
        "sample_rate": _sample_rate,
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
    return {"status": "stopping", "service": "voxcpm2"}


@app.post("/v1/audio/speech")
def speech(request: SpeechRequest) -> Response:
    global _load_error
    if not request.input.strip():
        raise HTTPException(status_code=422, detail="input must not be empty")
    if request.model not in {None, "", MODEL_ID}:
        raise HTTPException(status_code=422, detail="unknown TTS model")
    if request.response_format.lower() not in {"wav", "wave"}:
        raise HTTPException(status_code=422, detail="only wav response_format is supported")
    if request.speed is not None and request.speed != 1.0:
        raise HTTPException(status_code=422, detail="VoxCPM2 has no numeric speed control; express pace in instruct")
    model = None
    try:
        if torch is None or np is None or sf is None:
            raise RuntimeError("VoxCPM2 runtime dependencies are unavailable")
        delivery = (request.instruct or DEFAULT_INSTRUCTION).strip()
        designed_text = f"({delivery}){request.input.strip()}"
        with _model_lock, torch.inference_mode():
            _set_seed(request.seed)
            model = get_model()
            audio = model.generate(text=designed_text, cfg_value=2.0, inference_timesteps=10, normalize=False, denoise=False, retry_badcase=True, retry_badcase_max_times=3)
            sample_rate = int(_sample_rate or model.tts_model.sample_rate)
        samples = np.asarray(audio, dtype=np.float32).squeeze()
        buffer = io.BytesIO()
        sf.write(buffer, samples, sample_rate, format="WAV", subtype="PCM_16")
        _load_error = None
        return Response(content=buffer.getvalue(), media_type="audio/wav", headers={"X-TTS-Seed": str(request.seed)})
    except HTTPException:
        raise
    except Exception as exc:
        _load_error = str(exc)
        raise HTTPException(status_code=503, detail=f"VoxCPM2 inference failed: {exc}") from exc
    finally:
        if not KEEP_MODEL_LOADED:
            model = None
            release_model()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("VOXCPM2_PORT", "9881")))
