"""Loopback-only web control plane for the local model catalog."""

from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.windows_task_job import WindowsTaskJob


ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / "SERVICE_CATALOG.json"
WEB_ROOT = ROOT / "web" / "model-manager"
POWERSHELL = "powershell.exe"
_lock = threading.Lock()
_task_lock = threading.RLock()
_tasks: dict[str, dict[str, Any]] = {}
SESSION_TOKEN = secrets.token_urlsafe(32)
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


_HEALTH_OPENER = urllib.request.build_opener(NoRedirectHandler())

TASK_SPECS: dict[str, dict[str, Any]] = {
    "minimax-h3": {"script": "Generate-MiniMaxH3.ps1", "prompt": True, "refs": False, "lora": False},
    "minimax-h3-aftermidnight": {"script": "Generate-AfterMidnight.ps1", "prompt": True, "refs": True, "lora": True},
    "minimax-h3-dasiwa": {"script": "Generate-DasiwaMiniMaxH3.ps1", "prompt": True, "refs": True, "lora": False},
    "minimax-h3-raven": {"script": "Test-RavenMiniMaxH3.ps1", "prompt": False, "refs": False, "lora": False, "metadata_only": True},
    "minimax-h3-pinkfluffy": {"script": "Generate-PinkFluffyBunnyMiniMaxH3.ps1", "prompt": True, "refs": False, "lora": True},
}


def load_catalog() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def services_by_id() -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in load_catalog()["services"]}


def health_check(url: str, timeout: float = 1.5) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme != "http" or parsed.hostname not in LOOPBACK_HOSTS or parsed.username or parsed.password:
        return False
    try:
        with _HEALTH_OPENER.open(url, timeout=timeout) as response:
            return 200 <= response.status < 400
    except (OSError, urllib.error.URLError):
        return False


def gpu_state() -> dict[str, Any] | None:
    command = [
        "nvidia-smi",
        "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
        "--format=csv,noheader,nounits",
    ]
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    fields = [part.strip() for part in result.stdout.splitlines()[0].split(",")]
    if len(fields) < 5:
        return None
    try:
        return {
            "name": fields[0],
            "total_mib": int(fields[1]),
            "used_mib": int(fields[2]),
            "free_mib": int(fields[3]),
            "utilization_percent": int(fields[4]),
        }
    except ValueError:
        return None


def service_state(service: dict[str, Any]) -> dict[str, Any]:
    endpoint = service.get("endpoint")
    running = bool(endpoint and health_check(endpoint["health_url"]))
    with _task_lock:
        latest_task = next(
            (task for task in reversed(list(_tasks.values())) if task["service"] == service["id"]),
            None,
        )
        active_task_summary = task_summary(latest_task) if latest_task else None
        active_task = bool(active_task_summary and active_task_summary["status"] == "running")
    return {
        "id": service["id"],
        "display_name": service["display_name"],
        "visible": service.get("visible", True),
        "notes": service.get("notes", ""),
        "model_ids": service.get("model_ids", []),
        "capabilities": service.get("capabilities", []),
        "access": service["access"],
        "protocol": service["protocol"],
        "gpu_mode": service["runtime"].get("gpu_mode", "unknown"),
        "endpoint": endpoint["base_url"] if endpoint else None,
        "webui_url": endpoint.get("webui_url") if endpoint else None,
        "webui_note": endpoint.get("webui_note", "") if endpoint else "No standalone WebUI",
        "port": endpoint["port"] if endpoint else None,
        "command": service.get("lifecycle", {}).get("command_script"),
        "state": "running" if (running or active_task) else ("ready" if service["access"] == "http" else "cli"),
        "running": bool(running or active_task),
        "task": active_task_summary,
        "conflicts_with": service["runtime"].get("conflicts_with", []),
    }


def current_state() -> dict[str, Any]:
    catalog = load_catalog()
    with ThreadPoolExecutor(max_workers=min(12, len(catalog["services"]) + 1)) as pool:
        service_future = pool.map(service_state, catalog["services"])
        gpu_future = pool.submit(gpu_state)
        services = list(service_future)
        gpu = gpu_future.result()
    with _task_lock:
        tasks = [task_summary(task) for task in _tasks.values()]
    return {
        "project": str(ROOT),
        "services": services,
        "gpu": gpu,
        "tasks": tasks,
    }


def task_summary(task: dict[str, Any] | None) -> dict[str, Any] | None:
    if not task:
        return None
    process = task["process"]
    if task["status"] == "running" and process.poll() is not None:
        task["status"] = "succeeded" if process.returncode == 0 else "failed"
        task["exit_code"] = process.returncode
        if job := task.pop("job", None):
            job.close()
        audit(f"task {task['id']} service={task['service']} status={task['status']} exit={process.returncode}")
    return {
        "id": task["id"],
        "service": task["service"],
        "status": task["status"],
        "pid": process.pid,
        "started_at": task["started_at"],
        "log": str(task["log_path"].relative_to(ROOT)),
        "output": task.get("output"),
        "exit_code": task.get("exit_code"),
    }


def audit(message: str) -> None:
    stamp = __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds")
    with (ROOT / ".agent_history.log").open("a", encoding="utf-8") as stream:
        stream.write(f"[{stamp}] [WEB] {message}\n")


def run_manager(script: str, service_id: str) -> tuple[bool, str]:
    command = [
        POWERSHELL,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(ROOT / script),
        "-Name",
        service_id,
    ]
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=360)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    output = (result.stdout + "\n" + result.stderr).strip()
    return result.returncode == 0, output[-4000:]


def contained_path(value: str, label: str, must_exist: bool = False) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is required")
    path = (ROOT / value).resolve() if not Path(value).is_absolute() else Path(value).resolve()
    if ROOT not in path.parents:
        raise ValueError(f"{label} must remain inside the project directory")
    if must_exist and not path.exists():
        raise ValueError(f"{label} does not exist")
    return path


def build_task_command(service_id: str, params: dict[str, Any], task_id: str) -> tuple[list[str], str | None]:
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    spec = TASK_SPECS[service_id]
    allowed = {"prompt", "output", "width", "height", "video_frames", "steps", "seed", "lora_strength", "disable_lora", "ref_image", "ref_video", "ref_audio", "first_frame", "last_frame"}
    unknown = set(params) - allowed
    if unknown:
        raise ValueError(f"Unsupported task fields: {', '.join(sorted(unknown))}")
    if spec["prompt"] and (not isinstance(params.get("prompt"), str) or not params["prompt"].strip()):
        raise ValueError("Prompt cannot be empty")
    if isinstance(params.get("prompt"), str) and len(params["prompt"]) > 4000:
        raise ValueError("Prompt is too long")
    output = params.get("output") or f"outputs\\model-manager\\{service_id}\\{task_id}.webm"
    output_path = contained_path(output, "Output")
    if (ROOT / "outputs").resolve() not in output_path.parents or output_path.exists():
        raise ValueError("Output must be a new file inside outputs")
    if output_path.suffix.lower() not in {".webm", ".avi", ".webp"}:
        raise ValueError("Output must use .webm, .avi, or .webp")
    args: list[str] = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / spec["script"])]
    if spec.get("metadata_only"):
        args.append("-MetadataOnly")
        return ["powershell.exe", *args], None

    def numeric(name: str, default: int, minimum: int, maximum: int) -> str:
        value = params.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value or not minimum <= int(value) <= maximum:
            raise ValueError(f"{name} must be between {minimum} and {maximum}")
        return str(int(value))

    args += ["-Prompt", params["prompt"], "-Output", str(output_path)]
    base_h3 = service_id == "minimax-h3"
    width = numeric("width", 640 if base_h3 else 320, 128, 1280)
    height = numeric("height", 384 if base_h3 else 192, 128, 1280)
    frames = numeric("video_frames", 124 if base_h3 else 22, 5 if base_h3 else 1, 362 if base_h3 else 361)
    if base_h3 and (int(width) % 32 or int(height) % 32 or int(frames) % 17 != 5):
        raise ValueError("H3 requires dimensions divisible by 32 and frames equal to 17*k+5")
    args += ["-Width", width, "-Height", height, "-VideoFrames", frames,
             "-Steps", numeric("steps", 8 if base_h3 else 1, 1, 30 if base_h3 else 40),
             "-Seed", numeric("seed", 11, -2_147_483_648, 2_147_483_647)]
    for key, flag in (("first_frame", "-FirstFrame"), ("last_frame", "-LastFrame")):
        if params.get(key):
            if not base_h3:
                raise ValueError("First/last frame inputs require minimax-h3 FL2VA")
            frame = contained_path(params[key], key, True)
            if not frame.is_file() or frame.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                raise ValueError("Frame must be a PNG, JPEG or WebP file")
            args += [flag, str(frame)]
    if spec["lora"]:
        strength = params.get("lora_strength", 0.5)
        if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0 <= float(strength) <= 2:
            raise ValueError("lora_strength must be between 0 and 2")
        args += ["-LoraStrength", str(float(strength))]
        if params.get("disable_lora"):
            args.append("-DisableLora")
    if spec["refs"]:
        for key, flag, must_be_file in (("ref_image", "-RefImage", True), ("ref_video", "-RefVideo", False), ("ref_audio", "-RefAudio", True)):
            if params.get(key):
                path = contained_path(params[key], key, True)
                if must_be_file and not path.is_file():
                    raise ValueError(f"{key} must be a file")
                if key == "ref_video" and not path.is_dir():
                    raise ValueError("ref_video must be a directory")
                args += [flag, str(path)]
    return ["powershell.exe", *args], str(output_path.relative_to(ROOT))


def launch_task(service_id: str, params: dict[str, Any], switch: bool = True) -> dict[str, Any]:
    if service_id not in TASK_SPECS:
        raise ValueError("Service does not support CLI tasks")
    if not isinstance(switch, bool):
        raise ValueError("switch must be a boolean")
    services = services_by_id()
    task_id = uuid.uuid4().hex[:12]
    command, output = build_task_command(service_id, params, task_id)
    with _lock, _task_lock:
        for task in _tasks.values():
            summary = task_summary(task)
            if summary["status"] == "running":
                raise RuntimeError("A GPU task is already running; wait or cancel it first")
        stopped: list[str] = []
        target = services[service_id]
        if not switch:
            for conflict_id in target["runtime"].get("conflicts_with", []):
                if service_state(services[conflict_id])["running"]:
                    raise RuntimeError(f"Stop conflicting service first: {conflict_id}")
        if switch and not target["runtime"].get("gpu_mode", "").endswith("unsupported"):
            for conflict_id in target["runtime"].get("conflicts_with", []):
                conflict = services.get(conflict_id)
                if conflict and conflict["access"] == "http" and service_state(conflict)["running"]:
                    ok, text = run_manager("Stop-LocalModel.ps1", conflict_id)
                    if not ok:
                        raise RuntimeError(f"Could not stop {conflict_id}: {text}")
                    stopped.append(conflict_id)
        job_dir = ROOT / "outputs" / "services" / "model-manager" / "jobs"
        job_dir.mkdir(parents=True, exist_ok=True)
        log_path = job_dir / f"{task_id}.log"
        log = log_path.open("w", encoding="utf-8")
        job = None
        process = None
        try:
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if os.name == "nt":
                job = WindowsTaskJob()
                flags |= 0x00000004  # CREATE_SUSPENDED
            process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, text=True, creationflags=flags)
            if job:
                job.attach_and_resume(process)
        except Exception:
            if process:
                process.kill()
                process.wait(timeout=5)
            if job:
                job.close()
            log.close()
            raise
        log.close()
        task = {"id": task_id, "service": service_id, "status": "running", "process": process, "started_at": datetime.now().astimezone().isoformat(timespec="seconds"), "log_path": log_path, "output": output}
        if job:
            task["job"] = job
        _tasks[task_id] = task
        audit(f"task-start {task_id} service={service_id} stopped={','.join(stopped) or '-'}")
        return {"task": task_summary(task), "stopped": stopped}


def cancel_task(task_id: str) -> dict[str, Any]:
    with _task_lock:
        task = _tasks.get(task_id)
        if not task:
            raise ValueError("Unknown task")
        if task["status"] != "running":
            return {"task": task_summary(task)}
        process = task["process"]
        if task.get("job"):
            task["job"].terminate()
        elif os.name == "nt":
            result = subprocess.run(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if result.returncode != 0 and process.poll() is None:
                raise RuntimeError((result.stderr or result.stdout or "task cancellation failed").strip())
        else:  # pragma: no cover
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Task process did not exit after cancellation") from exc
        task["status"] = "cancelled"
        task["exit_code"] = process.returncode
        if job := task.pop("job", None):
            job.close()
        audit(f"task-cancel {task_id} service={task['service']}")
        return {"task": task_summary(task)}


def perform_action(action: str, service_id: str | None = None) -> dict[str, Any]:
    services = services_by_id()
    if action != "stop-all":
        if not service_id or service_id not in services:
            raise ValueError("Unknown service")
        target = services[service_id]
        if target["access"] != "http":
            raise ValueError("CLI-only services are launched with their command script")

    with _lock:
        if action == "start":
            target = services[service_id]  # type: ignore[index]
            for conflict_id in target["runtime"].get("conflicts_with", []):
                conflict = services.get(conflict_id)
                if conflict and service_state(conflict)["running"]:
                    raise RuntimeError(f"Stop conflicting service first: {conflict_id}")
            ok, output = run_manager("Start-LocalModel.ps1", service_id)  # type: ignore[arg-type]
            audit(f"start {service_id} ok={ok}")
            if not ok:
                raise RuntimeError(output or "start failed")
            return {"action": action, "service": service_id, "output": output}

        if action == "stop":
            ok, output = run_manager("Stop-LocalModel.ps1", service_id)  # type: ignore[arg-type]
            audit(f"stop {service_id} ok={ok}")
            if not ok:
                raise RuntimeError(output or "stop failed")
            return {"action": action, "service": service_id, "output": output}

        if action == "switch":
            target = services[service_id]  # type: ignore[index]
            stopped: list[str] = []
            for conflict_id in target["runtime"].get("conflicts_with", []):
                conflict = services.get(conflict_id)
                if conflict and conflict["access"] == "cli" and service_state(conflict)["running"]:
                    raise RuntimeError(f"Cancel conflicting GPU task first: {conflict_id}")
                if conflict and conflict["access"] == "http" and service_state(conflict)["running"]:
                    ok, output = run_manager("Stop-LocalModel.ps1", conflict_id)
                    if not ok:
                        raise RuntimeError(f"Could not stop {conflict_id}: {output}")
                    stopped.append(conflict_id)
            ok, output = run_manager("Start-LocalModel.ps1", service_id)  # type: ignore[arg-type]
            audit(f"switch {service_id} stopped={','.join(stopped) or '-'} ok={ok}")
            if not ok:
                raise RuntimeError(output or "switch start failed")
            return {"action": action, "service": service_id, "stopped": stopped, "output": output}

        if action == "stop-all":
            targets = [
                item["id"]
                for item in services.values()
                if item["access"] == "http" and service_state(item)["running"]
            ]
            stopped: list[str] = []
            failures: list[dict[str, str]] = []
            with _task_lock:
                for task in _tasks.values():
                    if task_summary(task)["status"] == "running":
                        try:
                            cancel_task(task["id"])
                            stopped.append(task["service"])
                        except RuntimeError as exc:
                            failures.append({"service": task["service"], "error": str(exc)})
            for target_id in targets:
                ok, output = run_manager("Stop-LocalModel.ps1", target_id)
                if not ok:
                    failures.append({"service": target_id, "error": output or "stop failed"})
                else:
                    stopped.append(target_id)
            audit(
                f"stop-all stopped={','.join(stopped) or '-'} "
                f"failed={','.join(item['service'] for item in failures) or '-'}"
            )
            return {"action": action, "stopped": stopped, "failures": failures}

    raise ValueError("Unsupported action")


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalModelManager/1.0"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        return

    def send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_security_headers()
        self.end_headers()
        self.safe_write(body)

    def send_security_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def safe_write(self, body: bytes) -> None:
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return

    def request_host_is_loopback(self) -> bool:
        host = self.headers.get("Host", "")
        try:
            parsed = urllib.parse.urlsplit(f"//{host}")
            return parsed.hostname in LOOPBACK_HOSTS and parsed.username is None and parsed.password is None
        except ValueError:
            return False

    def mutation_is_authorized(self) -> bool:
        if not self.request_host_is_loopback():
            return False
        origin = self.headers.get("Origin")
        if origin and origin.rstrip("/").lower() != f"http://{self.headers['Host']}".lower():
            return False
        token = self.headers.get("X-Local-Model-Manager-Token", "")
        return hmac.compare_digest(token, SESSION_TOKEN)

    def do_GET(self) -> None:  # noqa: N802
        if not self.request_host_is_loopback():
            self.send_json({"error": "loopback host required"}, 403)
            return
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/session":
            self.send_json({"token": SESSION_TOKEN})
            return
        if path == "/api/state":
            self.send_json(current_state())
            return
        if path.startswith("/api/tasks/") and path.endswith("/output"):
            task_id = path.removeprefix("/api/tasks/").removesuffix("/output").strip("/")
            with _task_lock:
                task = _tasks.get(task_id)
                if not task or task_summary(task)["status"] != "succeeded" or not task.get("output"):
                    self.send_json({"error": "output not ready"}, 404)
                    return
                output_path = contained_path(task["output"], "Output")
                if (ROOT / "outputs").resolve() not in output_path.parents or not output_path.is_file():
                    self.send_json({"error": "output unavailable"}, 404)
                    return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="' + task_id + output_path.suffix + '"')
            self.send_header("Content-Length", str(output_path.stat().st_size))
            self.send_security_headers()
            self.end_headers()
            with output_path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    self.safe_write(chunk)
            return
        if path.startswith("/api/tasks/") and path.endswith("/log"):
            task_id = path.removeprefix("/api/tasks/").removesuffix("/log").strip("/")
            with _task_lock:
                task = _tasks.get(task_id)
                if not task:
                    self.send_json({"error": "unknown task"}, 404)
                    return
                body = task["log_path"].read_text(encoding="utf-8", errors="replace")[-12000:]
            self.send_json({"task": task_summary(task), "log": body})
            return
        if path in ("/", "/index.html"):
            self.serve_file("index.html", "text/html; charset=utf-8")
            return
        if path == "/assets/app.css":
            self.serve_file("app.css", "text/css; charset=utf-8")
            return
        if path == "/assets/app.js":
            self.serve_file("app.js", "text/javascript; charset=utf-8")
            return
        self.send_json({"error": "not found"}, 404)

    def serve_file(self, name: str, content_type: str) -> None:
        path = WEB_ROOT / name
        if not path.is_file():
            self.send_json({"error": "asset not found"}, 404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_security_headers()
        self.end_headers()
        self.safe_write(body)

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        if not path.startswith("/api/"):
            self.send_json({"error": "not found"}, 404)
            return
        if self.headers.get_content_type().lower() != "application/json":
            self.send_json({"ok": False, "error": "Content-Type must be application/json"}, 415)
            return
        if not self.mutation_is_authorized():
            self.send_json({"ok": False, "error": "mutation authorization failed"}, 403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 16_384:
                raise ValueError("request too large")
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("request body must be a JSON object")
            action = path.removeprefix("/api/")
            if action == "run":
                result = launch_task(payload.get("service"), payload.get("params") or {}, payload.get("switch", True))
            elif action.startswith("tasks/") and action.endswith("/cancel"):
                result = cancel_task(action.removeprefix("tasks/").removesuffix("/cancel").strip("/"))
            elif action == "shutdown":
                audit("manager shutdown requested")
                self.send_json({"ok": True, "action": "shutdown"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            else:
                result = perform_action(action, payload.get("service"))
            failures = result.get("failures", [])
            self.send_json({"ok": not failures, **result}, 409 if failures else 200)
        except (ValueError, RuntimeError, json.JSONDecodeError) as exc:
            self.send_json({"ok": False, "error": str(exc)}, 400)
        except Exception as exc:  # pragma: no cover - defensive HTTP boundary
            self.send_json({"ok": False, "error": str(exc)}, 500)


def serve(port: int = 8765) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.block_on_close = False
    data_root = ROOT / "data"
    data_root.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now().astimezone().isoformat(timespec="seconds")
    state = {
        data_root / "model-manager.pid": str(os.getpid()),
        data_root / "model-manager.port": str(port),
        data_root / "model-manager.control-token": SESSION_TOKEN,
        data_root / "model-manager.executable": sys.executable,
        data_root / "model-manager.started-at": started_at,
        data_root / "model-manager.lock": str(os.getpid()),
    }
    written_state: dict[Path, str] = {}
    try:
        lock_path = data_root / "model-manager.lock"
        with lock_path.open("x", encoding="utf-8") as stream:
            stream.write(str(os.getpid()))
        written_state[lock_path] = str(os.getpid())
        for path, value in state.items():
            if path != lock_path:
                path.write_text(value, encoding="utf-8")
                written_state[path] = value
        print(f"[READY] Local model manager http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
    finally:
        server.server_close()
        for path, value in written_state.items():
            try:
                if path.read_text(encoding="utf-8").strip() == value:
                    path.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    serve(args.port)
