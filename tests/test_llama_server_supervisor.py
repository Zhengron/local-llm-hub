from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from services import llama_server_supervisor as supervisor


class FakeProcess:
    def __init__(self, pid: int = 4242, returncode: int | None = None, wait_effects=None):
        self.pid = pid
        self.returncode = returncode
        self.wait_effects = list(wait_effects or [])
        self.terminated = False
        self.killed = False
        self.wait_timeouts: list[float | None] = []

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.wait_timeouts.append(timeout)
        if self.wait_effects:
            effect = self.wait_effects.pop(0)
            if isinstance(effect, BaseException):
                raise effect
            self.returncode = effect
        elif self.returncode is None:
            self.returncode = 0
        return self.returncode


class ErrorProcess(FakeProcess):
    def terminate(self):
        raise PermissionError("denied")


class ControlledStopProcess(FakeProcess):
    def wait(self, timeout=None):
        if timeout is not None:
            return super().wait(timeout)
        deadline = time.monotonic() + 2
        while not self.terminated and time.monotonic() < deadline:
            time.sleep(0.01)
        self.returncode = 1
        return self.returncode


class AutoStopServer:
    def __init__(self, _address, _token, managed, _service_id):
        self.managed = managed

    def serve_forever(self):
        self.managed.request_stop()

    def shutdown(self):
        return None

    def server_close(self):
        return None


class LlamaSupervisorTests(unittest.TestCase):
    def test_containment_executable_and_pid_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            tools = root / "tools"
            data = root / "data"
            tools.mkdir()
            executable = tools / "llama-server.exe"
            executable.write_bytes(b"exe")

            self.assertEqual(supervisor.resolve_runtime_executable(str(executable), tools), executable.resolve())
            self.assertIsNone(supervisor.resolve_contained_file(None, data, "pid"))
            with self.assertRaisesRegex(RuntimeError, "runtime executable does not exist"):
                supervisor.resolve_runtime_executable(str(tools / "missing.exe"), tools)
            with self.assertRaisesRegex(RuntimeError, "must be inside"):
                supervisor.resolve_contained_file(str(root / "outside.pid"), data, "pid")

            pid_file = data / "services" / "runtime.pid"
            supervisor.write_runtime_pid(pid_file, 123)
            self.assertEqual(pid_file.read_text(encoding="ascii"), "123")
            supervisor.remove_runtime_pid(pid_file, 999)
            self.assertTrue(pid_file.exists())
            supervisor.remove_runtime_pid(pid_file, 123)
            self.assertFalse(pid_file.exists())
            supervisor.write_runtime_pid(None, 123)
            supervisor.remove_runtime_pid(None, 123)

    def test_managed_process_stop_paths_and_cleanup(self) -> None:
        exited = FakeProcess(returncode=0)
        self.assertTrue(supervisor.ManagedProcess(exited, None).stop())
        self.assertFalse(exited.terminated)

        normal = FakeProcess()
        self.assertTrue(supervisor.ManagedProcess(normal, None).stop(1, 1))
        self.assertTrue(normal.terminated)
        self.assertFalse(normal.killed)

        timed_out = FakeProcess(wait_effects=[subprocess.TimeoutExpired("llama", 1), 0])
        self.assertTrue(supervisor.ManagedProcess(timed_out, None).stop(1, 2))
        self.assertTrue(timed_out.terminated)
        self.assertTrue(timed_out.killed)
        self.assertEqual(timed_out.wait_timeouts, [1, 2])

        denied = ErrorProcess()
        self.assertFalse(supervisor.ManagedProcess(denied, None).stop())

        with tempfile.TemporaryDirectory() as temporary:
            pid_file = Path(temporary) / "runtime.pid"
            pid_file.write_text("4242", encoding="ascii")
            supervisor.ManagedProcess(FakeProcess(), pid_file).cleanup()
            self.assertFalse(pid_file.exists())

    def test_control_server_rejects_invalid_requests_and_stops_child(self) -> None:
        process = FakeProcess()
        managed = supervisor.ManagedProcess(process, None)
        server = supervisor.ControlServer(("127.0.0.1", 0), "secret", managed, "qwen-text")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with self.assertRaises(urllib.error.HTTPError) as missing:
                urllib.request.urlopen(urllib.request.Request(base + "/missing", method="POST"), timeout=2)
            self.assertEqual(missing.exception.code, 404)

            with self.assertRaises(urllib.error.HTTPError) as forbidden:
                urllib.request.urlopen(
                    urllib.request.Request(base + "/internal/shutdown", method="POST"), timeout=2
                )
            self.assertEqual(forbidden.exception.code, 403)

            request = urllib.request.Request(base + "/internal/shutdown", method="POST")
            request.add_header(supervisor.CONTROL_HEADER, "secret")
            with urllib.request.urlopen(request, timeout=2) as response:
                payload = json.loads(response.read())
            self.assertEqual(payload, {"status": "stopping", "service": "qwen-text"})
            deadline = time.monotonic() + 2
            while not process.terminated and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(process.terminated)
            self.assertTrue(managed.stop_requested.is_set())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_run_supervisor_normal_exit_and_setup_failure_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            pid_file = Path(temporary) / "runtime.pid"
            normal = FakeProcess(wait_effects=[7])
            with patch.object(supervisor.subprocess, "Popen", return_value=normal) as popen:
                result = supervisor.run_supervisor(
                    Path("llama-server.exe"), ["--port", "8000"], "127.0.0.1", 0, "token", pid_file, "qwen-text"
                )
            self.assertEqual(result, 7)
            self.assertFalse(pid_file.exists())
            popen.assert_called_once_with(
                ["llama-server.exe", "--port", "8000"], cwd=supervisor.ROOT
            )

            failed = FakeProcess()
            with patch.object(supervisor.subprocess, "Popen", return_value=failed), patch.object(
                supervisor, "ControlServer", side_effect=OSError("bind failed")
            ):
                with self.assertRaisesRegex(OSError, "bind failed"):
                    supervisor.run_supervisor(
                        Path("llama-server.exe"), [], "127.0.0.1", 1, "token", pid_file, "qwen-text"
                    )
            self.assertTrue(failed.terminated)
            self.assertFalse(pid_file.exists())

        with self.assertRaisesRegex(RuntimeError, "control host"):
            supervisor.run_supervisor(Path("x"), [], "0.0.0.0", 1, "token", None, "qwen-text")
        with self.assertRaisesRegex(RuntimeError, "control token"):
            supervisor.run_supervisor(Path("x"), [], "127.0.0.1", 1, "", None, "qwen-text")
        with self.assertRaisesRegex(RuntimeError, "service id"):
            supervisor.run_supervisor(Path("x"), [], "127.0.0.1", 1, "token", None, "Qwen Text")

        controlled = ControlledStopProcess()
        with patch.object(supervisor.subprocess, "Popen", return_value=controlled), patch.object(
            supervisor, "ControlServer", AutoStopServer
        ):
            self.assertEqual(
                supervisor.run_supervisor(Path("llama-server.exe"), [], "127.0.0.1", 1, "token", None, "qwen-text"),
                0,
            )
        self.assertTrue(controlled.terminated)

    def test_parse_args_and_main_wiring(self) -> None:
        with patch.dict("os.environ", {"LOCAL_LLAMA_CONTROL_TOKEN": "token"}):
            args = supervisor.parse_args(
                [
                    "--control-port",
                    "18000",
                    "--runtime-pid-file",
                    "runtime.pid",
                    "--executable",
                    "llama-server.exe",
                    "--service-id",
                    "qwen-text",
                    "--",
                    "--port",
                    "8000",
                ]
            )
        self.assertEqual(args.runtime_args, ["--port", "8000"])
        with self.assertRaises(SystemExit):
            supervisor.parse_args(
                ["--control-port", "70000", "--control-token", "token", "--executable", "x", "--service-id", "qwen-text"]
            )

        executable = Path("resolved.exe")
        pid_file = Path("runtime.pid")
        with patch.object(supervisor, "parse_args", return_value=args), patch.object(
            supervisor, "resolve_runtime_executable", return_value=executable
        ), patch.object(supervisor, "resolve_contained_file", return_value=pid_file), patch.object(
            supervisor, "run_supervisor", return_value=9
        ) as run:
            self.assertEqual(supervisor.main([]), 9)
        run.assert_called_once_with(
            executable,
            ["--port", "8000"],
            "127.0.0.1",
            18000,
            "token",
            pid_file,
            "qwen-text",
        )


if __name__ == "__main__":
    unittest.main()
