from __future__ import annotations

import gc
import importlib.util
import os
import secrets
from pathlib import Path
from threading import RLock, Timer
from uuid import uuid4

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile


ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = (ROOT / "data").resolve()
TEMP_ROOT = (ROOT / "temp" / "whisper").resolve()
DEFAULT_MODEL = ROOT / "models" / "faster-whisper-small"
MODEL_PATH = Path(os.environ.get("FASTER_WHISPER_MODEL_PATH", str(DEFAULT_MODEL))).resolve()
MODEL_ID = os.environ.get("FASTER_WHISPER_MODEL_ID", "faster-whisper-small").strip()
DEVICE = os.environ.get("FASTER_WHISPER_DEVICE", "cpu").strip()
COMPUTE_TYPE = os.environ.get(
    "FASTER_WHISPER_COMPUTE_TYPE", "float16" if DEVICE == "cuda" else "int8"
).strip()
UNLOAD_AFTER_REQUEST = os.environ.get("FASTER_WHISPER_UNLOAD_AFTER_REQUEST", "1").strip().lower() not in {
    "0", "false", "no"
}
CONTROL_TOKEN = os.environ.get("FASTER_WHISPER_CONTROL_TOKEN", "")
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
app = FastAPI(title="local-llm-faster-whisper", version="1.0.0")
_model = None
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
        raise RuntimeError("FASTER_WHISPER_PID_FILE must be inside the local-llm data directory") from exc
    root.mkdir(parents=True, exist_ok=True)
    candidate.write_text(str(os.getpid()), encoding="ascii")
    return candidate


RUNTIME_PID_FILE = write_runtime_pid(os.environ.get("FASTER_WHISPER_PID_FILE"))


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
    return {"status": "stopping", "service": "faster-whisper"}


def get_model():
    global _model, _load_error
    if _model is not None:
        return _model
    with _model_lock:
        if _model is not None:
            return _model
        if not MODEL_PATH.is_dir():
            _load_error = f"model directory not found: {MODEL_PATH}"
            raise RuntimeError(_load_error)
        if importlib.util.find_spec("faster_whisper") is None:
            _load_error = "faster-whisper runtime dependency is unavailable"
            raise RuntimeError(_load_error)
        try:
            from faster_whisper import WhisperModel

            _model = WhisperModel(str(MODEL_PATH), device=DEVICE, compute_type=COMPUTE_TYPE)
            _load_error = None
            return _model
        except Exception as exc:
            _load_error = str(exc)
            raise


def release_model() -> None:
    global _model
    with _model_lock:
        _model = None
        gc.collect()


@app.get("/health")
def health() -> dict[str, object]:
    dependency_ready = importlib.util.find_spec("faster_whisper") is not None
    runtime_ready = MODEL_PATH.is_dir() and dependency_ready
    return {
        "status": "ok" if runtime_ready else "degraded",
        "service": "faster-whisper",
        "model": MODEL_ID,
        "model_path": str(MODEL_PATH),
        "device": DEVICE,
        "compute_type": COMPUTE_TYPE,
        "dependency_ready": dependency_ready,
        "loaded": _model is not None,
        "unload_after_request": UNLOAD_AFTER_REQUEST,
        "error": _load_error,
    }


@app.get("/v1/models")
def models() -> dict[str, object]:
    return {"object": "list", "data": [{"id": MODEL_ID, "object": "model", "owned_by": "local"}]}


@app.post("/v1/audio/transcriptions")
async def transcribe(
    file: UploadFile = File(...),
    model: str = Form(MODEL_ID),
    language: str = Form("zh"),
    response_format: str = Form("verbose_json"),
    timestamp_granularities: list[str] = Form(default=["word"], alias="timestamp_granularities[]"),
) -> dict[str, object]:
    global _load_error
    if model != MODEL_ID:
        raise HTTPException(status_code=422, detail="unknown transcription model")
    if response_format != "verbose_json" or "word" not in timestamp_granularities:
        raise HTTPException(status_code=422, detail="word timestamp verbose_json output is required")
    suffix = Path(file.filename or "audio.wav").suffix.lower()
    if suffix not in {".wav", ".mp3", ".m4a", ".mp4", ".webm", ".ogg"}:
        raise HTTPException(status_code=422, detail="unsupported audio file type")
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if not content or len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=422, detail="audio file is empty or exceeds 50MB")
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    temporary = TEMP_ROOT / f"{uuid4().hex}{suffix}"
    temporary.write_bytes(content)
    runtime = None
    segments = None
    try:
        with _model_lock:
            runtime = get_model()
            segments, info = runtime.transcribe(
                str(temporary), language=language or None, word_timestamps=True,
                vad_filter=True, beam_size=5, condition_on_previous_text=False,
            )
            segment_items = list(segments)
        words = [
            {"word": word.word, "start": word.start, "end": word.end, "probability": word.probability}
            for segment in segment_items for word in (segment.words or [])
            if word.start is not None and word.end is not None
        ]
        text = "".join(segment.text for segment in segment_items).strip()
        duration = max((float(word["end"]) for word in words), default=float(getattr(info, "duration", 0.0)))
        _load_error = None
        return {"task": "transcribe", "language": getattr(info, "language", language), "duration": duration, "text": text, "words": words}
    except Exception as exc:
        _load_error = str(exc)
        raise HTTPException(status_code=503, detail=f"Whisper inference failed: {exc}") from exc
    finally:
        if temporary.is_file():
            temporary.unlink()
        if UNLOAD_AFTER_REQUEST:
            runtime = None
            segments = None
            release_model()


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("FASTER_WHISPER_PORT", "9890")))
