from __future__ import annotations

import argparse
import os
import runpy
import sys
import threading
from pathlib import Path

try:
    from .llama_server_supervisor import ControlServer
except ImportError:  # Script execution places the services directory on sys.path.
    from llama_server_supervisor import ControlServer


ROOT = Path(__file__).resolve().parents[1]


class CurrentProcess:
    def __init__(self, exit_function=os._exit):
        self.exit_function = exit_function

    def request_stop(self) -> bool:
        self.exit_function(0)
        return True


def _contained(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"path must remain inside project root: {resolved}") from exc
    return resolved


def run_comfy(
    main_path: Path,
    pid_path: Path,
    arguments: list[str],
    root: Path = ROOT,
    control_host: str | None = None,
    control_port: int | None = None,
    control_token: str = "",
    service_id: str = "qwen-image-2-1",
) -> int:
    main_path = _contained(root, main_path)
    pid_path = _contained(root, pid_path)
    if not main_path.is_file():
        raise FileNotFoundError(f"ComfyUI main file is missing: {main_path}")

    pid_path.parent.mkdir(parents=True, exist_ok=True)
    process_id = str(os.getpid())
    temporary = pid_path.with_suffix(pid_path.suffix + ".tmp")
    temporary.write_text(process_id + "\n", encoding="ascii")
    os.replace(temporary, pid_path)
    previous_argv = sys.argv
    previous_path = sys.path.copy()
    control_server = None
    control_thread = None
    try:
        if control_port is not None:
            if control_host != "127.0.0.1" or not control_token:
                raise ValueError("control server requires a loopback host and non-empty token")
            control_server = ControlServer(
                (control_host, control_port), control_token, CurrentProcess(), service_id
            )
            control_thread = threading.Thread(target=control_server.serve_forever, daemon=True)
            control_thread.start()
        sys.argv = [str(main_path), *arguments]
        sys.path.insert(0, str(main_path.parent))
        runpy.run_path(str(main_path), run_name="__main__")
    finally:
        sys.argv = previous_argv
        sys.path[:] = previous_path
        if control_server is not None:
            control_server.shutdown()
            control_server.server_close()
        if control_thread is not None:
            control_thread.join(timeout=2)
        try:
            if pid_path.read_text(encoding="ascii").strip() == process_id:
                pid_path.unlink()
        except FileNotFoundError:
            pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--main", required=True, type=Path)
    parser.add_argument("--runtime-pid-file", required=True, type=Path)
    parser.add_argument("--control-host", default="127.0.0.1")
    parser.add_argument("--control-port", type=int)
    parser.add_argument("--control-token", default=os.environ.get("LOCAL_COMFY_CONTROL_TOKEN", ""))
    parser.add_argument("--service-id", default="qwen-image-2-1")
    args, comfy_arguments = parser.parse_known_args()
    return run_comfy(
        args.main,
        args.runtime_pid_file,
        comfy_arguments,
        control_host=args.control_host,
        control_port=args.control_port,
        control_token=args.control_token,
        service_id=args.service_id,
    )


if __name__ == "__main__":
    raise SystemExit(main())
