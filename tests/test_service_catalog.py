from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / "SERVICE_CATALOG.json"


def run_powershell(script: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / script),
            *arguments,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


class ServiceCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        cls.services = cls.catalog["services"]
        cls.by_id = {service["id"]: service for service in cls.services}

    def test_catalog_contract_and_schema_are_present(self) -> None:
        self.assertEqual(self.catalog["schema_version"], "1.0.0")
        self.assertEqual(self.catalog["catalog_id"], "local-llm")
        self.assertTrue(self.catalog["policy"]["loopback_only"])
        self.assertTrue(self.catalog["policy"]["business_repositories_are_clients_only"])
        self.assertTrue((ROOT / "SERVICE_CATALOG.schema.json").is_file())

    def test_ids_and_http_ports_are_unique(self) -> None:
        ids = [service["id"] for service in self.services]
        ports = [service["endpoint"]["port"] for service in self.services if service["endpoint"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ports), len(set(ports)))

    def test_http_endpoints_are_loopback_and_port_consistent(self) -> None:
        for service in self.services:
            if service["access"] != "http":
                self.assertIsNone(service["endpoint"])
                continue
            with self.subTest(service=service["id"]):
                endpoint = service["endpoint"]
                for key in ("base_url", "health_url"):
                    parsed = urlparse(endpoint[key])
                    self.assertEqual(parsed.scheme, "http")
                    self.assertIn(parsed.hostname, {"127.0.0.1", "localhost", "::1"})
                    self.assertEqual(parsed.port, endpoint["port"])

    def test_catalog_paths_are_relative_contained_and_exist(self) -> None:
        for service in self.services:
            paths = [service["runtime"]["expected_executable"]]
            paths.extend(service["paths"].get("models", []))
            paths.extend(service["paths"].get("runtimes", []))
            paths.extend(service["paths"].get("workflows", []))
            if service["access"] == "http":
                paths.append(service["lifecycle"]["start_script"])
                self.assertEqual(
                    service["lifecycle"]["start_parameters"]["Port"],
                    service["endpoint"]["port"],
                )
            else:
                paths.append(service["lifecycle"]["command_script"])
            for value in paths:
                with self.subTest(service=service["id"], path=value):
                    pure = PurePosixPath(value.replace("\\", "/"))
                    self.assertFalse(pure.is_absolute())
                    self.assertNotIn("..", pure.parts)
                    self.assertTrue(ROOT.joinpath(*pure.parts).exists())

    def test_conflicts_reference_catalog_and_are_symmetric(self) -> None:
        for service in self.services:
            for conflict in service["runtime"]["conflicts_with"]:
                with self.subTest(service=service["id"], conflict=conflict):
                    self.assertIn(conflict, self.by_id)
                    self.assertIn(service["id"], self.by_id[conflict]["runtime"]["conflicts_with"])

    def test_untracked_storage_is_git_ignored(self) -> None:
        ignored = set(self.catalog["policy"]["untracked_storage"])
        patterns = {
            line.rstrip("/")
            for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")
        }
        self.assertTrue(ignored.issubset(patterns))

    def test_catalog_cli_returns_machine_readable_json(self) -> None:
        result = run_powershell("Get-LocalModelCatalog.ps1", "-AsJson")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["catalog_id"], "local-llm")

    def test_catalog_validator_accepts_known_service(self) -> None:
        result = run_powershell("Test-LocalModel.ps1", "-Name", "sd-turbo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("loopback-endpoint", result.stdout)

    def test_unknown_service_is_rejected_without_side_effects(self) -> None:
        result = run_powershell("Get-LocalModelCatalog.ps1", "-Name", "missing")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unknown local model service", result.stderr)

    def test_cli_only_service_cannot_be_started_as_daemon(self) -> None:
        result = run_powershell("Start-LocalModel.ps1", "-Name", "minimax-h3")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CLI-only", result.stderr)

    def test_stop_manager_has_process_ownership_guards(self) -> None:
        text = (ROOT / "Stop-LocalModel.ps1").read_text(encoding="utf-8")
        common = (ROOT / "lib" / "LocalModel.Common.ps1").read_text(encoding="utf-8")
        self.assertIn("MatchesRecordedProcess", text)
        self.assertIn("expected_executable", (CATALOG_PATH).read_text(encoding="utf-8"))
        self.assertIn("Refusing to stop PID", text)
        self.assertIn("taskkill.exe /PID", text)
        self.assertIn("function Stop-ProcessTree", text)
        self.assertIn("RuntimeProcesses", text)
        self.assertIn("may be elevated", text)
        self.assertIn("return -not (Get-Process -Id $ProcessId", text)
        self.assertIn("runtime_pid_file", text)
        self.assertIn("MatchesRuntimePid", text)
        self.assertIn("X-Local-Model-Control", text)
        self.assertIn("Remove-Item -LiteralPath $OwnedPidPath", text)
        self.assertIn("netstat.exe -ano -p tcp", common)
        self.assertNotIn("Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue", common)

    def test_faster_whisper_tracks_runtime_pid_and_graceful_shutdown(self) -> None:
        service = self.by_id["faster-whisper"]
        lifecycle = service["lifecycle"]
        self.assertEqual(
            lifecycle["runtime_pid_file"],
            "data/services/faster-whisper.runtime.pid",
        )
        self.assertEqual(
            lifecycle["control_token_file"],
            "data/services/faster-whisper.control-token",
        )
        self.assertEqual(
            lifecycle["shutdown_url"],
            "http://127.0.0.1:9890/internal/shutdown",
        )
        start = (ROOT / "Start-Whisper.ps1").read_text(encoding="utf-8")
        server = (ROOT / "services" / "whisper_server.py").read_text(encoding="utf-8")
        self.assertIn("FASTER_WHISPER_CONTROL_TOKEN", start)
        self.assertIn("faster-whisper.control-token", start)
        self.assertIn('@app.post("/internal/shutdown"', server)
        self.assertIn("X-Local-Model-Control", (ROOT / "Stop-LocalModel.ps1").read_text(encoding="utf-8"))

    def test_llama_service_uses_privilege_independent_supervisor_shutdown(self) -> None:
        expected = {
            "qwen-text": ("Start-Qwen.ps1", 18080),
        }
        stop = (ROOT / "Stop-LocalModel.ps1").read_text(encoding="utf-8")
        server = (ROOT / "services" / "llama_server_supervisor.py").read_text(encoding="utf-8")
        for service_id, (script_name, control_port) in expected.items():
            lifecycle = self.by_id[service_id]["lifecycle"]
            self.assertEqual(lifecycle["runtime_pid_file"], f"data/services/{service_id}.runtime.pid")
            self.assertEqual(lifecycle["control_token_file"], f"data/services/{service_id}.control-token")
            self.assertEqual(lifecycle["shutdown_url"], f"http://127.0.0.1:{control_port}/internal/shutdown")
            self.assertEqual(lifecycle["shutdown_timeout_seconds"], 30)
            self.assertEqual(lifecycle["start_parameters"]["ControlPort"], control_port)
            start = (ROOT / script_name).read_text(encoding="utf-8")
            self.assertIn(f"{service_id}.control-token", start)
            self.assertIn("LOCAL_LLAMA_CONTROL_TOKEN", start)
            self.assertIn("llama_server_supervisor.py", start)
            self.assertNotIn("'--control-token'", start)
        self.assertIn("llama_server_supervisor.py", start)
        self.assertIn('if ($ControlTokenPath -and (Test-Path', stop)
        self.assertNotIn("$Service.endpoint.port).Count -gt 0) {", stop.split("if ($ControlTokenPath", 1)[1].split("}", 1)[0])
        self.assertIn("/internal/shutdown", server)
        self.assertIn("compare_digest", server)
        self.assertIn("self.process.terminate()", server)
        self.assertIn("$RemainingControl", stop)
        self.assertIn("$RemainingControl = @(if ($ShutdownPort)", stop)
        self.assertIn("Test-RecordedRuntimeAlive", stop)

    def test_tts_services_are_centrally_managed(self) -> None:
        self.assertEqual(self.catalog["profiles"]["auto-video"][-3:-1], ["voxcpm2", "cosyvoice3"])
        for service_id, port, host in (("voxcpm2", 9881, "windows"), ("cosyvoice3", 9882, "wsl2")):
            service = self.by_id[service_id]
            lifecycle = service["lifecycle"]
            with self.subTest(service=service_id):
                self.assertEqual(service["endpoint"]["port"], port)
                self.assertEqual(service["runtime"]["host"], host)
                self.assertEqual(lifecycle["runtime_pid_file"], f"data/services/{service_id}.runtime.pid")
                self.assertEqual(lifecycle["control_token_file"], f"data/services/{service_id}.control-token")
                self.assertEqual(lifecycle["shutdown_url"], f"http://127.0.0.1:{port}/internal/shutdown")
        stop = (ROOT / "Stop-LocalModel.ps1").read_text(encoding="utf-8")
        for marker in ("Test-WslOwnedRuntime", "Stop-WslRuntime", "command_marker", "kill -TERM", "kill -KILL"):
            self.assertIn(marker, stop)

    def test_model_download_policy_is_modelscope_first(self) -> None:
        downloader = (ROOT / "lib" / "model_download.py").read_text(encoding="utf-8")
        self.assertIn('PROVIDERS = ("modelscope", "hf-mirror", "huggingface")', downloader)
        self.assertIn('"https://hf-mirror.com"', downloader)
        self.assertIn('"https://huggingface.co"', downloader)
        self.assertIn("active.json", downloader)
        self.assertIn("downloads", downloader)

    def test_qwen_image_21_is_registered_as_an_isolated_gpu_service(self) -> None:
        service = self.by_id["qwen-image-2-1"]
        self.assertEqual(service["endpoint"]["port"], 8191)
        self.assertEqual(service["lifecycle"]["start_script"], "Start-QwenImage21-ComfyUI.ps1")
        self.assertEqual(
            service["lifecycle"]["runtime_pid_file"],
            "data/services/qwen-image-2-1.runtime.pid",
        )
        self.assertEqual(
            service["lifecycle"]["shutdown_url"],
            "http://127.0.0.1:18191/internal/shutdown",
        )
        self.assertEqual(
            service["lifecycle"]["control_token_file"],
            "data/services/qwen-image-2-1.control-token",
        )
        self.assertEqual(
            service["runtime"]["expected_executable"],
            "tools/ComfyUI-Qwen21/.venv/Scripts/python.exe",
        )
        self.assertIn("z-image-comfyui", service["runtime"]["conflicts_with"])
        self.assertIn("qwen-image-2-1", self.by_id["z-image-comfyui"]["runtime"]["conflicts_with"])
        self.assertIn("Qwen Research License", service["notes"])
        self.assertIn("head-swap", service["capabilities"])
        self.assertIn("Alissonerdx/BFS-Best-Face-Swap", service["model_ids"])
        self.assertIn("workflows/bfs-head-swap-qwen21-api.json", service["paths"]["workflows"])

    def test_start_manager_repairs_duplicate_path_environment(self) -> None:
        common = (ROOT / "lib" / "LocalModel.Common.ps1").read_text(encoding="utf-8")
        start = (ROOT / "Start-LocalModel.ps1").read_text(encoding="utf-8")
        self.assertIn("Repair-LocalModelProcessPathEnvironment", common)
        self.assertIn("SetEnvironmentVariable('Path'", common)
        self.assertIn("UseShellExecute = $true", start)
        self.assertLess(
            start.index("Repair-LocalModelProcessPathEnvironment"),
            start.index("ProcessStartInfo"),
        )
        self.assertIn("PidPreflightValue", start)
        self.assertLess(start.index("PidPreflightValue"), start.index("[System.Diagnostics.Process]::Start"))


if __name__ == "__main__":
    unittest.main()
