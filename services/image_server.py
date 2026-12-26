from __future__ import annotations

import base64
import io
import os
import threading
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator


MODEL_ID = os.environ.get("IMAGE_MODEL_ID", "stabilityai/sd-turbo").strip()
MODEL_SOURCE = os.environ.get("IMAGE_MODEL_PATH", MODEL_ID).strip()
CPU_OFFLOAD = os.environ.get("IMAGE_CPU_OFFLOAD", "1").strip().lower() not in {"0", "false", "no"}
STEPS = max(1, min(4, int(os.environ.get("IMAGE_INFERENCE_STEPS", "2"))))
app = FastAPI(title="local-llm-sd-turbo", version="1.0.0")
_pipeline = None
_pipeline_lock = threading.RLock()


class ImageRequest(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=4_000)
    size: str = "768x432"
    n: int = Field(default=1, ge=1, le=1)
    response_format: Literal["b64_json"] = "b64_json"

    @field_validator("size")
    @classmethod
    def validate_size(cls, value: str) -> str:
        try:
            width, height = (int(part) for part in value.lower().split("x", 1))
        except (TypeError, ValueError) as exc:
            raise ValueError("size must use WIDTHxHEIGHT") from exc
        if width < 256 or height < 256 or width > 1024 or height > 1024:
            raise ValueError("image dimensions must be between 256 and 1024")
        if width % 8 or height % 8 or width * height > 786_432:
            raise ValueError("image dimensions must be multiples of 8 and at most 786432 pixels")
        return f"{width}x{height}"


def get_pipeline():
    global _pipeline
    if _pipeline is not None:
        return _pipeline
    with _pipeline_lock:
        if _pipeline is not None:
            return _pipeline
        import torch
        from diffusers import AutoPipelineForText2Image

        if not torch.cuda.is_available():
            raise RuntimeError("CUDA is required for the local image service")
        pipeline = AutoPipelineForText2Image.from_pretrained(
            MODEL_SOURCE,
            torch_dtype=torch.float16,
            variant="fp16",
            use_safetensors=True,
            local_files_only=Path(MODEL_SOURCE).is_dir(),
        )
        pipeline.set_progress_bar_config(disable=True)
        if CPU_OFFLOAD:
            pipeline.enable_model_cpu_offload()
        else:
            pipeline.to("cuda")
        _pipeline = pipeline
        return pipeline


@app.get("/health")
def health() -> dict[str, object]:
    try:
        import torch

        cuda = torch.cuda.is_available()
    except ImportError:
        cuda = False
    return {
        "status": "ok" if cuda else "degraded",
        "cuda": cuda,
        "model": MODEL_ID,
        "local_model": Path(MODEL_SOURCE).is_dir(),
        "loaded": _pipeline is not None,
    }


@app.post("/v1/images/generations")
def generate(payload: ImageRequest) -> dict[str, object]:
    if payload.model not in {MODEL_ID, "sd-turbo"}:
        raise HTTPException(status_code=422, detail="unknown image model")
    width, height = (int(part) for part in payload.size.split("x", 1))
    try:
        with _pipeline_lock:
            image = get_pipeline()(
                prompt=payload.prompt,
                width=width,
                height=height,
                num_inference_steps=STEPS,
                guidance_scale=0.0,
            ).images[0]
    except (ImportError, OSError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return {
        "created": int(time.time()),
        "data": [{"b64_json": base64.b64encode(buffer.getvalue()).decode("ascii")}],
    }


if __name__ == "__main__":  # pragma: no cover - exercised by the PowerShell HTTP smoke test
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("IMAGE_PORT", "7861")))
