from __future__ import annotations

import json
import http.client
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services import model_manager_server as manager  # noqa: E402


class ModelManagerTests(unittest.TestCase):
    def test_catalog_state_contains_all_services_and_cli_boundary(self) -> None:
        with patch.object(manager, "health_check", return_value=False):
            state = manager.current_state()
        self.assertEqual(len(state["services"]), len(json.loads((ROOT / "SERVICE_CATALOG.json").read_text(encoding="utf-8"))["services"]))
        cli = next(item for item in state["services"] if item["access"] == "cli")
        self.assertEqual(cli["state"], "cli")
        self.assertFalse(cli["running"])

    def test_unknown_and_cli_actions_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            manager.perform_action("start", "missing-service")
        cli_id = next(item["id"] for item in manager.load_catalog()["services"] if item["access"] == "cli")
        with self.assertRaises(ValueError):
            manager.perform_action("start", cli_id)

    def test_start_refuses_active_gpu_conflict(self) -> None:
        services = manager.services_by_id()
        target = next(item for item in services.values() if item["access"] == "http")
        conflict_id = target["runtime"]["conflicts_with"][0]
        conflict = services[conflict_id]
        with patch.object(manager, "service_state", side_effect=lambda item: {"running": item["id"] == conflict_id}), patch.object(manager, "run_manager") as run:
            with self.assertRaisesRegex(RuntimeError, "Stop conflicting service first"):
                manager.perform_action("start", target["id"])
        run.assert_not_called()

    def test_asset_routes_are_contained_and_loopback_default_is_declared(self) -> None:
        self.assertTrue((ROOT / "web" / "model-manager" / "index.html").is_file())
        self.assertTrue((ROOT / "web" / "model-manager" / "app.css").is_file())
        self.assertIn('("127.0.0.1", port)', (ROOT / "services" / "model_manager_server.py").read_text())

    def test_dashboard_exposes_api_webui_and_hides_unusable_entries(self) -> None:
        catalog = manager.load_catalog()
        by_id = {item["id"]: item for item in catalog["services"]}
        self.assertNotIn("qwen-multimodal", by_id)
        self.assertEqual(by_id["qwen-text"]["endpoint"]["webui_url"], "http://127.0.0.1:8080")
        self.assertIsNone(by_id["sd-turbo"]["endpoint"]["webui_url"])
        for service_id in ("minimax-h3-dasiwa", "minimax-h3-raven", "minimax-h3-pinkfluffy"):
            self.assertFalse(by_id[service_id]["visible"])
        state = manager.service_state(by_id["sd-turbo"])
        self.assertIn("webui_url", state)
        app = (ROOT / "web" / "model-manager" / "app.js").read_text(encoding="utf-8")
        self.assertIn("item.visible !== false", app)
        self.assertIn("endpoint-api", app)
        self.assertIn("endpoint-webui", app)
        self.assertIn("action === 'stop-all' ? '全部服务'", app)
        self.assertIn("const payload = action === 'stop-all' ? {} : {service};", app)
        self.assertIn("document.querySelector('#stop-all').disabled = false;", app)
        self.assertIn("全部停止完成", app)
        self.assertIn("X-Local-Model-Manager-Token", app)
        self.assertIn("全部停止部分完成", app)

    def test_stop_all_attempts_every_running_service_before_reporting_failure(self) -> None:
        services = [item for item in manager.services_by_id().values() if item["access"] == "http"][:2]
        running = {item["id"] for item in services}
        with patch.object(
            manager, "service_state", side_effect=lambda item: {"running": item["id"] in running}
        ), patch.object(manager, "run_manager", side_effect=[(False, "first failure"), (True, "stopped")]) as run:
            result = manager.perform_action("stop-all")
        self.assertEqual([call.args[1] for call in run.call_args_list], [item["id"] for item in services])
        self.assertEqual(result["stopped"], [services[1]["id"]])
        self.assertEqual(result["failures"], [{"service": services[0]["id"], "error": "first failure"}])

    def test_stop_all_returns_all_successful_targets(self) -> None:
        target = next(item for item in manager.services_by_id().values() if item["access"] == "http")
        with patch.object(
            manager, "service_state", side_effect=lambda item: {"running": item["id"] == target["id"]}
        ), patch.object(manager, "run_manager", return_value=(True, "stopped")):
            result = manager.perform_action("stop-all")
        self.assertEqual(result, {"action": "stop-all", "stopped": [target["id"]], "failures": []})

    def test_health_check_rejects_non_loopback_urls_without_network_access(self) -> None:
        with patch.object(manager._HEALTH_OPENER, "open") as open_url:
            self.assertFalse(manager.health_check("https://example.com/health"))
            self.assertFalse(manager.health_check("http://user@127.0.0.1/health"))
            self.assertFalse(manager.health_check("http://[invalid/health"))
        open_url.assert_not_called()

    def test_health_check_uses_no_redirect_opener_and_handles_bad_gpu_output(self) -> None:
        response = Mock(status=204)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch.object(manager._HEALTH_OPENER, "open", return_value=response) as open_url:
            self.assertTrue(manager.health_check("http://127.0.0.1:9999/health"))
        open_url.assert_called_once()
        completed = SimpleNamespace(returncode=0, stdout="GPU, unknown, 1, 2, 3\n")
        with patch.object(manager.subprocess, "run", return_value=completed):
            self.assertIsNone(manager.gpu_state())
        self.assertIsNone(manager.NoRedirectHandler().redirect_request(None, None, 302, "Found", {}, "https://example.com"))

    def test_launch_task_rejects_non_boolean_switch(self) -> None:
        with self.assertRaisesRegex(ValueError, "switch must be a boolean"):
            manager.launch_task("minimax-h3", {"prompt": "test"}, "false")  # type: ignore[arg-type]

    def test_cancel_task_does_not_claim_success_when_taskkill_fails(self) -> None:
        process = Mock(pid=12345)
        process.poll.return_value = None
        task = {
            "id": "failed-cancel",
            "service": "minimax-h3",
            "status": "running",
            "process": process,
            "started_at": "2026-09-05T00:00:00+08:00",
            "log_path": ROOT / "temp" / "failed-cancel.log",
        }
        failed = SimpleNamespace(returncode=1, stdout="", stderr="Access denied")
        with patch.dict(manager._tasks, {task["id"]: task}, clear=True), patch.object(
            manager.subprocess, "run", return_value=failed
        ), patch.object(manager, "audit"):
            with self.assertRaisesRegex(RuntimeError, "Access denied"):
                manager.cancel_task(task["id"])
        self.assertEqual(task["status"], "running")

    def test_cancel_task_waits_for_exit_and_reports_timeout(self) -> None:
        process = Mock(pid=12346, returncode=-1)
        process.poll.return_value = None
        task = {
            "id": "cancelled-task",
            "service": "minimax-h3",
            "status": "running",
            "process": process,
            "started_at": "2026-09-05T00:00:00+08:00",
            "log_path": ROOT / "temp" / "cancelled-task.log",
        }
        stopped = SimpleNamespace(returncode=0, stdout="stopped", stderr="")
        with patch.dict(manager._tasks, {task["id"]: task}, clear=True), patch.object(
            manager.subprocess, "run", return_value=stopped
        ), patch.object(manager, "audit"):
            result = manager.cancel_task(task["id"])
        self.assertEqual(result["task"]["status"], "cancelled")
        process.wait.assert_called_once_with(timeout=5)

        process = Mock(pid=12347)
        process.poll.return_value = None
        process.wait.side_effect = manager.subprocess.TimeoutExpired("task", 5)
        task.update({"id": "timeout-task", "status": "running", "process": process})
        with patch.dict(manager._tasks, {task["id"]: task}, clear=True), patch.object(
            manager.subprocess, "run", return_value=stopped
        ), patch.object(manager, "audit"):
            with self.assertRaisesRegex(RuntimeError, "did not exit"):
                manager.cancel_task(task["id"])

    def test_manager_scripts_use_controlled_lifecycle_and_exact_pid_fallback(self) -> None:
        start = (ROOT / "Start-ModelManager.ps1").read_text(encoding="utf-8")
        stop = (ROOT / "Stop-ModelManager.ps1").read_text(encoding="utf-8")
        self.assertIn("Start-Process", start)
        self.assertIn("-WindowStyle Hidden", start)
        self.assertIn("model-manager.control-token", start)
        self.assertIn("/api/shutdown", stop)
        self.assertIn("X-Local-Model-Manager-Token", stop)
        self.assertIn("CommandLine.IndexOf($ServerPath", stop)
        self.assertNotIn("ProcessName -match 'python'", stop)

    def test_serve_writes_and_cleans_owned_state_files(self) -> None:
        fake_root = ROOT / "temp"
        data_root = fake_root / "data"
        data_root.mkdir(parents=True, exist_ok=True)
        state_names = (
            "model-manager.pid",
            "model-manager.port",
            "model-manager.control-token",
            "model-manager.executable",
            "model-manager.started-at",
            "model-manager.lock",
        )
        for name in state_names:
            path = data_root / name
            if path.exists():
                path.unlink()

        class FakeServer:
            closed = False

            def serve_forever(self) -> None:
                (data_root / "model-manager.port").unlink()

            def server_close(self) -> None:
                self.closed = True

        fake_server = FakeServer()
        with patch.object(manager, "ROOT", fake_root), patch.object(
            manager, "ThreadingHTTPServer", return_value=fake_server
        ) as server_type:
            manager.serve(18765)
        server_type.assert_called_once_with(("127.0.0.1", 18765), manager.Handler)
        self.assertTrue(fake_server.closed)
        for name in state_names:
            self.assertFalse((data_root / name).exists())


    def test_cli_command_builder_uses_allowlisted_script_and_contained_output(self) -> None:
        command, output = manager.build_task_command("minimax-h3", {"prompt": "test", "width": 320}, "abc123")
        self.assertEqual(command[0], "powershell.exe")
        self.assertTrue(any(item.endswith("Generate-MiniMaxH3.ps1") for item in command))
        self.assertTrue(output.startswith("outputs"))

    def test_cli_command_builder_rejects_escape_and_unknown_fields(self) -> None:
        with self.assertRaises(ValueError):
            manager.build_task_command("minimax-h3", {"prompt": "test", "output": "..\\outside.webm"}, "abc123")
        with self.assertRaises(ValueError):
            manager.build_task_command("minimax-h3", {"prompt": "test", "shell": "whoami"}, "abc123")

    def test_raven_task_is_metadata_only(self) -> None:
        command, output = manager.build_task_command("minimax-h3-raven", {}, "abc123")
        self.assertTrue(any(item.endswith("Test-RavenMiniMaxH3.ps1") for item in command))
        self.assertIn("-MetadataOnly", command)
        self.assertIsNone(output)


class ModelManagerHttpSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), manager.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def request(
        self,
        method: str,
        path: str,
        body: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, object], dict[str, str]]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        response_headers = {key.lower(): value for key, value in response.getheaders()}
        raw = response.read().decode("utf-8")
        payload = json.loads(raw) if response_headers.get("content-type", "").startswith("application/json") else {"raw": raw}
        connection.close()
        return response.status, payload, response_headers

    def test_session_and_assets_send_no_store_security_headers(self) -> None:
        status, payload, headers = self.request("GET", "/api/session")
        self.assertEqual(status, 200)
        self.assertEqual(payload["token"], manager.SESSION_TOKEN)
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertIn("no-store", headers["cache-control"])
        status, _, headers = self.request("GET", "/assets/app.js")
        self.assertEqual(status, 200)
        self.assertIn("default-src 'self'", headers["content-security-policy"])
        self.assertEqual(self.request("GET", "/")[0], 200)
        self.assertEqual(self.request("GET", "/assets/app.css")[0], 200)
        status, _, _ = self.request("GET", "/", headers={"Host": "[invalid"})
        self.assertEqual(status, 403)

        handler = object.__new__(manager.Handler)
        handler.wfile = Mock()
        handler.wfile.write.side_effect = BrokenPipeError()
        handler.safe_write(b"disconnected")

    def test_state_task_log_and_not_found_routes(self) -> None:
        with patch.object(manager, "current_state", return_value={"services": [], "gpu": None, "tasks": []}):
            status, payload, _ = self.request("GET", "/api/state?fresh=1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["services"], [])
        status, _, _ = self.request("GET", "/api/tasks/missing/log")
        self.assertEqual(status, 404)
        status, _, _ = self.request("GET", "/missing")
        self.assertEqual(status, 404)

    def test_mutations_require_json_same_origin_and_session_token(self) -> None:
        status, _, _ = self.request("POST", "/api/stop-all", body="{}")
        self.assertEqual(status, 415)
        status, _, _ = self.request(
            "POST", "/api/stop-all", body="{}", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 403)
        status, _, _ = self.request(
            "POST",
            "/api/stop-all",
            body="{}",
            headers={
                "Host": "[invalid",
                "Content-Type": "application/json",
                "X-Local-Model-Manager-Token": manager.SESSION_TOKEN,
            },
        )
        self.assertEqual(status, 403)
        status, _, _ = self.request(
            "POST",
            "/api/stop-all",
            body="{}",
            headers={
                "Content-Type": "application/json",
                "Origin": "https://malicious.example",
                "X-Local-Model-Manager-Token": manager.SESSION_TOKEN,
            },
        )
        self.assertEqual(status, 403)

    def test_payload_must_be_object_and_partial_stop_is_structured(self) -> None:
        headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
            "X-Local-Model-Manager-Token": manager.SESSION_TOKEN,
        }
        status, payload, _ = self.request("POST", "/api/stop-all", body="[]", headers=headers)
        self.assertEqual(status, 400)
        self.assertIn("JSON object", str(payload["error"]))
        oversized = {**headers, "Content-Length": "16385"}
        status, payload, _ = self.request("POST", "/api/stop-all", body="", headers=oversized)
        self.assertEqual(status, 400)
        self.assertIn("request too large", str(payload["error"]))
        status, _, _ = self.request("POST", "/not-api", body="{}", headers=headers)
        self.assertEqual(status, 404)
        result = {
            "action": "stop-all",
            "stopped": ["qwen-text"],
            "failures": [{"service": "qwen3-tts", "error": "denied"}],
        }
        with patch.object(manager, "perform_action", return_value=result):
            status, payload, _ = self.request("POST", "/api/stop-all", body="{}", headers=headers)
        self.assertEqual(status, 409)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["stopped"], ["qwen-text"])
        self.assertEqual(payload["failures"], result["failures"])

    def test_shutdown_route_stops_its_server(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), manager.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{port}",
            "X-Local-Model-Manager-Token": manager.SESSION_TOKEN,
        }
        with patch.object(manager, "audit"):
            connection.request("POST", "/api/shutdown", body="{}", headers=headers)
            response = connection.getresponse()
            payload = json.loads(response.read().decode("utf-8"))
        connection.close()
        thread.join(timeout=5)
        server.server_close()
        self.assertEqual(response.status, 200)
        self.assertEqual(payload["action"], "shutdown")
        self.assertFalse(thread.is_alive())

    def test_invalid_host_is_rejected(self) -> None:
        status, _, _ = self.request("GET", "/api/session", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

if __name__ == "__main__":
    unittest.main()
