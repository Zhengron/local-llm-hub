"""Loopback control supervisor for the local llama.cpp server process."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data"
TOOLS_ROOT = ROOT / "tools"
CONTROL_HEADER = "X-Local-Model-Control"


def resolve_contained_file(value: str | None, root: Path, label: str) -> Path | None:
    if not value:
        return None
    resolved_root = root.resolve()
    candidate = Path(value).resolve()
    try:
        candidate.relative_to(resolved_root)
    except ValueError as exc:
        raise RuntimeError(f"{label} must be inside {resolved_root}") from exc
    return candidate


def resolve_runtime_executable(value: str, tools_root: Path = TOOLS_ROOT) -> Path:
    candidate = resolve_contained_file(value, tools_root, "runtime executable")
    if candidate is None or not candidate.is_file():
        raise RuntimeError(f"runtime executable does not exist: {value}")
    return candidate


def write_runtime_pid(path: Path | None, process_id: int) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(process_id), encoding="ascii")


def remove_runtime_pid(path: Path | None, process_id: int) -> None:
    if path is None or not path.is_file():
        return
    try:
        recorded = path.read_text(encoding="ascii").strip()
    except OSError:
        return
    if recorded == str(process_id):
        path.unlink(missing_ok=True)


class ManagedProcess:
    def __init__(self, process: subprocess.Popen[bytes], runtime_pid_file: Path | None):
        self.process = process
        self.runtime_pid_file = runtime_pid_file
        self._stop_lock = threading.Lock()
        self.stop_requested = threading.Event()

    def request_stop(self) -> bool:
        self.stop_requested.set()
        return self.stop()

    def stop(self, terminate_timeout: float = 15, kill_timeout: float = 5) -> bool:
        with self._stop_lock:
            if self.process.poll() is not None:
                return True
            try:
                self.process.terminate()
                self.process.wait(timeout=terminate_timeout)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=kill_timeout)
            except OSError:
                return self.process.poll() is not None
            return self.process.poll() is not None

    def cleanup(self) -> None:
        remove_runtime_pid(self.runtime_pid_file, self.process.pid)


class ControlServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int], token: str, managed: ManagedProcess, service_id: str):
        super().__init__(address, ControlHandler)
        self.control_token = token
        self.managed = managed
        self.service_id = service_id


class ControlHandler(BaseHTTPRequestHandler):
    server: ControlServer

    def send_json(self, status: int, payload: dict[str, str]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
        if self.path != "/internal/shutdown":
            self.send_json(404, {"detail": "Not found"})
            return
        supplied = self.headers.get(CONTROL_HEADER, "")
        if not supplied or not hmac.compare_digest(supplied, self.server.control_token):
            self.send_json(403, {"detail": "Invalid local model control token"})
            return
        self.send_json(200, {"status": "stopping", "service": self.server.service_id})
        threading.Thread(target=self.server.managed.request_stop, daemon=True).start()

    def log_message(self, _format: str, *_args: object) -> None:
        return


def run_supervisor(
    executable: Path,
    runtime_args: list[str],
    control_host: str,
    control_port: int,
    control_token: str,
    runtime_pid_file: Path | None,
    service_id: str,
) -> int:
    if control_host != "127.0.0.1":
        raise RuntimeError("control host must be 127.0.0.1")
    if not control_token:
        raise RuntimeError("control token must not be empty")
    if not service_id or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in service_id):
        raise RuntimeError("service id must use lowercase letters, digits, and hyphens")

    process = subprocess.Popen([str(executable), *runtime_args], cwd=ROOT)
    managed = ManagedProcess(process, runtime_pid_file)
    server: ControlServer | None = None
    server_thread: threading.Thread | None = None
    try:
        write_runtime_pid(runtime_pid_file, process.pid)
        server = ControlServer((control_host, control_port), control_token, managed, service_id)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        return_code = process.wait()
        return 0 if managed.stop_requested.is_set() else return_code
    finally:
        managed.stop()
        managed.cleanup()
        if server is not None:
            server.shutdown()
            server.server_close()
        if server_thread is not None:
            server_thread.join(timeout=2)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--control-host", default="127.0.0.1")
    parser.add_argument("--control-port", type=int, required=True)
    parser.add_argument("--control-token", default=os.environ.get("LOCAL_LLAMA_CONTROL_TOKEN", ""))
    parser.add_argument("--runtime-pid-file")
    parser.add_argument("--executable", required=True)
    parser.add_argument("--service-id", required=True)
    parser.add_argument("runtime_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.runtime_args[:1] == ["--"]:
        args.runtime_args = args.runtime_args[1:]
    if not 1 <= args.control_port <= 65535:
        parser.error("control port must be between 1 and 65535")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    executable = resolve_runtime_executable(args.executable)
    runtime_pid_file = resolve_contained_file(args.runtime_pid_file, DATA_ROOT, "runtime PID file")
    return run_supervisor(
        executable,
        args.runtime_args,
        args.control_host,
        args.control_port,
        args.control_token,
        runtime_pid_file,
        args.service_id,
    )


if __name__ == "__main__":
    sys.exit(main())
