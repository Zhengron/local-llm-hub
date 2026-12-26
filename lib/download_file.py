from __future__ import annotations

import argparse
import hashlib
import os
import time
from pathlib import Path

import requests


CHUNK_SIZE = 8 * 1024 * 1024


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, destination: Path, expected_sha256: str, retries: int) -> None:
    if retries < 1:
        raise ValueError("retries must be at least 1")
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")

    for attempt in range(1, retries + 1):
        offset = partial.stat().st_size if partial.exists() else 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        try:
            with requests.get(url, headers=headers, stream=True, timeout=(30, 120)) as response:
                response.raise_for_status()
                resumed = offset > 0 and response.status_code == 206
                mode = "ab" if resumed else "wb"
                if offset and not resumed:
                    offset = 0
                total = int(response.headers.get("Content-Length", "0")) + offset
                written = offset
                next_report = time.monotonic()
                with partial.open(mode) as stream:
                    for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                        if not chunk:
                            continue
                        stream.write(chunk)
                        written += len(chunk)
                        if time.monotonic() >= next_report:
                            percent = (written / total * 100) if total else 0
                            print(
                                f"[WAIT] {destination.name} {percent:.1f}% "
                                f"({written / 1024**3:.2f}/{total / 1024**3:.2f} GiB)",
                                flush=True,
                            )
                            next_report = time.monotonic() + 10
            actual = sha256(partial)
            if actual.lower() != expected_sha256.lower():
                raise RuntimeError(
                    f"SHA-256 mismatch for {destination.name}: expected "
                    f"{expected_sha256}, got {actual}"
                )
            os.replace(partial, destination)
            print(f"[DONE] {destination.name} sha256={actual}", flush=True)
            return
        except (OSError, requests.RequestException) as exc:
            if attempt == retries:
                raise RuntimeError(
                    f"download failed after {retries} attempts; partial retained at {partial}: {exc}"
                ) from exc
            delay = min(2 ** (attempt - 1), 60)
            print(f"[RETRY] attempt {attempt}/{retries}: {exc}; waiting {delay}s", flush=True)
            time.sleep(delay)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--destination", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--retries", type=int, default=20)
    args = parser.parse_args()
    download(args.url, args.destination.resolve(), args.sha256, args.retries)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
