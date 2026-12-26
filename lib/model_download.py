from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class ModelSpec:
    key: str
    model_id: str


MODELS = {
    "voxcpm2": ModelSpec("voxcpm2", "OpenBMB/VoxCPM2"),
    "cosyvoice3": ModelSpec("cosyvoice3", "FunAudioLLM/Fun-CosyVoice3-0.5B-2512"),
}
PROVIDERS = ("modelscope", "hf-mirror", "huggingface")


def _has_payload(path: Path) -> bool:
    return path.is_dir() and any(item.is_file() for item in path.rglob("*"))


def _download_modelscope(model_id: str, target: Path, cache: Path) -> None:
    from modelscope.hub.snapshot_download import snapshot_download

    snapshot_download(model_id, local_dir=str(target), cache_dir=str(cache))


def _download_huggingface(model_id: str, target: Path, cache: Path, endpoint: str) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(repo_id=model_id, local_dir=str(target), cache_dir=str(cache), endpoint=endpoint)


def provider_handlers() -> dict[str, Callable[[str, Path, Path], None]]:
    return {
        "modelscope": _download_modelscope,
        "hf-mirror": lambda model_id, target, cache: _download_huggingface(model_id, target, cache, "https://hf-mirror.com"),
        "huggingface": lambda model_id, target, cache: _download_huggingface(model_id, target, cache, "https://huggingface.co"),
    }


def write_active(root: Path, spec: ModelSpec, provider: str, target: Path) -> Path:
    active = root / "models" / spec.key / "active.json"
    active.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "model_key": spec.key,
        "provider": provider,
        "model_id": spec.model_id,
        "path": target.relative_to(root).as_posix(),
        "downloaded_at": datetime.now(timezone.utc).isoformat(),
    }
    temporary = active.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, active)
    return active


def download_model(root: Path, spec: ModelSpec, handlers: dict[str, Callable[[str, Path, Path], None]] | None = None) -> tuple[str, Path]:
    handlers = handlers or provider_handlers()
    errors: list[str] = []
    for provider in PROVIDERS:
        target = root / "models" / spec.key / provider
        cache_provider = "modelscope" if provider == "modelscope" else "huggingface"
        cache = root / "downloads" / cache_provider
        target.mkdir(parents=True, exist_ok=True)
        cache.mkdir(parents=True, exist_ok=True)
        try:
            if not _has_payload(target):
                handlers[provider](spec.model_id, target, cache)
            if not _has_payload(target):
                raise RuntimeError("provider completed without model files")
            write_active(root, spec, provider, target)
            return provider, target
        except Exception as exc:
            errors.append(f"{provider}: {exc}")
    raise RuntimeError("all model providers failed; " + " | ".join(errors))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--model", required=True, choices=[*MODELS, "all"])
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = args.root.resolve()
    keys = list(MODELS) if args.model == "all" else [args.model]
    for key in keys:
        provider, target = download_model(root, MODELS[key])
        print(json.dumps({"model": key, "provider": provider, "path": str(target)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
