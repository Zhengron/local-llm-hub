"""Independent, serial H3 submission to a local ComfyUI instance."""
from __future__ import annotations

import argparse
import json
import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "workflows/minimax-h3/quality-t2v-api.json"


def request(base, route, body=None):
    parsed = urlsplit(base)
    if (parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ("", "/")):
        raise ValueError("ComfyUI must be a loopback HTTP origin")
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(base.rstrip("/") + route, data=data, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=30) as response:
        return json.load(response)


def build_workflow(prompt, width=1344, height=768, frames=124, steps=25,
                   seed=20260908, first=None, last=None, reference=None):
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 24000:
        raise ValueError("Prompt must contain 1..24000 characters")
    if any(type(n) is not int or not 256 <= n <= 2048 or n % 32 for n in (width, height)):
        raise ValueError("Dimensions must be multiples of 32 in 256..2048")
    if type(frames) is not int or not 124 <= frames <= 362 or frames % 17 != 5:
        raise ValueError("Frames must be 17*k+5 within trained range 124..362")
    if type(steps) is not int or not 1 <= steps <= 50 or type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("Invalid steps or seed")
    if reference and (first or last):
        raise ValueError("Reference and first/last frame modes are separate workflows")
    graph = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    graph["5"]["inputs"].update(prompt=prompt, width=width, height=height, length=frames)
    graph["7"]["inputs"]["noise_seed"] = seed
    graph["9"]["inputs"]["steps"] = steps
    if reference:
        graph["1"]["inputs"]["unet_name"] = "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
        graph["5"]["class_type"] = "MiniMaxH3ReferenceToVideo"
        graph["5"]["inputs"].update(audio_vae=["4", 0], ref_image_size="match")
        graph["9"]["inputs"]["scheduler"] = "beta"
    for node, name, value in (("15", "first_frame", first), ("16", "last_frame", last),
                              ("17", "ref_images.ref_image_0", reference)):
        if value:
            relative = Path(value)
            input_root = (ROOT / "inputs/comfyui").resolve()
            target = (input_root / relative).resolve()
            if relative.is_absolute() or not target.is_relative_to(input_root) or not target.is_file():
                raise ValueError("Input images must exist inside inputs/comfyui")
            graph[node] = {"class_type": "LoadImage", "inputs": {"image": relative.as_posix()}}
            graph["5"]["inputs"][name] = [node, 0]
    return graph


def telemetry():
    result = {"time": time.time()}
    try:
        raw = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,power.draw,temperature.gpu",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True,
                             timeout=5, check=True).stdout.strip()
        result["gpu_util_mem_mib_total_mib_watts_celsius"] = raw
    except (OSError, subprocess.SubprocessError) as exc:
        result["gpu_error"] = type(exc).__name__
    try:
        import psutil
        memory = psutil.virtual_memory()
        result.update(ram_available_bytes=memory.available, ram_total_bytes=memory.total,
                      cpu_percent=psutil.cpu_percent())
    except ImportError:
        result["ram_error"] = "psutil unavailable"
    return result


def output_paths(entry):
    output_root = (ROOT / "outputs/comfyui").resolve()
    paths = []
    for node in entry.get("outputs", {}).values():
        for item in node.get("images", []):
            if item.get("type") != "output" or not item.get("filename"):
                continue
            relative = Path(item.get("subfolder") or "") / item["filename"]
            target = (output_root / relative).resolve()
            if not target.is_relative_to(output_root):
                raise RuntimeError("ComfyUI returned an output path outside the configured directory")
            if target.is_file():
                paths.append(target)
    return paths


def run(graph, base="http://127.0.0.1:8188", timeout=14400, poll=10):
    if timeout <= 0 or poll <= 0:
        raise ValueError("Timeout and polling interval must be positive")
    queue = request(base, "/queue")
    if queue.get("queue_running") or queue.get("queue_pending"):
        raise RuntimeError("ComfyUI already has work; refusing to add a competing quality job")
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
    folder = ROOT / "outputs/minimax-h3-runs" / run_id
    folder.mkdir(parents=True)
    graph["14"]["inputs"]["filename_prefix"] = "minimax-h3/" + run_id
    (folder / "prompt.json").write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
    with (ROOT / ".agent_history.log").open("a", encoding="utf-8") as audit:
        audit.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] [COMFY] Submit independent H3 run {run_id}\n")
    queued = request(base, "/prompt", {"client_id": run_id, "prompt": graph})
    if not queued.get("prompt_id"):
        raise RuntimeError(f"ComfyUI rejected workflow: {queued}")
    prompt_id = queued["prompt_id"]
    (folder / "submitted.json").write_text(json.dumps(queued), encoding="utf-8")
    print(f"[EXEC] prompt_id={prompt_id} records={folder}", flush=True)
    deadline = time.monotonic() + timeout
    with (folder / "telemetry.jsonl").open("a", encoding="utf-8") as stream:
        while time.monotonic() < deadline:
            sample = telemetry()
            stream.write(json.dumps(sample) + "\n")
            stream.flush()
            entry = request(base, "/history/" + prompt_id).get(prompt_id)
            if entry:
                (folder / "history.json").write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
                if entry.get("status", {}).get("status_str") == "error":
                    raise RuntimeError(f"ComfyUI generation failed; inspect {folder / 'history.json'}")
                if entry.get("status", {}).get("completed"):
                    outputs = output_paths(entry)
                    if not outputs:
                        raise RuntimeError("ComfyUI completed without a present, contained output file")
                    (folder / "result.json").write_text(
                        json.dumps({"prompt_id": prompt_id, "outputs": [str(path) for path in outputs]}, indent=2),
                        encoding="utf-8",
                    )
                    print(f"[SUCCESS] {prompt_id} output={outputs[0]} records={folder}", flush=True)
                    return folder
            print(f"[EXEC] waiting {prompt_id} GPU={sample.get('gpu_util_mem_mib_total_mib_watts_celsius', 'unknown')}", flush=True)
            time.sleep(poll)
    # Never use global /interrupt: it can cancel somebody else's next job after a race.
    raise TimeoutError(f"Wait ended; ComfyUI task {prompt_id} may still run. Reconnect using {folder / 'submitted.json'}; no unrelated job interrupted.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", help="Defaults to the complex ceramics example")
    parser.add_argument("--width", type=int, default=1344)
    parser.add_argument("--height", type=int, default=768)
    parser.add_argument("--frames", type=int, default=124)
    parser.add_argument("--steps", type=int, default=25)
    parser.add_argument("--seed", type=int, default=20260908)
    parser.add_argument("--first")
    parser.add_argument("--last")
    parser.add_argument("--reference")
    parser.add_argument("--timeout", type=int, default=14400)
    parser.add_argument("--base", default="http://127.0.0.1:8188")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    prompt = args.prompt or json.loads(TEMPLATE.read_text(encoding="utf-8"))["5"]["inputs"]["prompt"]
    graph = build_workflow(prompt, args.width, args.height, args.frames, args.steps,
                           args.seed, args.first, args.last, args.reference)
    if args.dry_run:
        print(json.dumps(graph, ensure_ascii=False, indent=2))
    else:
        run(graph, args.base, args.timeout)


if __name__ == "__main__":
    main()
