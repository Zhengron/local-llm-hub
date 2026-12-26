from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services import comfy_h3


class ComfyH3WorkflowTests(unittest.TestCase):
    def test_downloader_is_pinned_resumable_and_hash_checked(self):
        text = (comfy_h3.ROOT / "Download-ComfyH3.ps1").read_text(encoding="utf-8")
        for marker in (
            "a98869194787969724c7425d95d0ed73ce9202af",
            "e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a",
            "35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6",
            "9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779",
            "--continue-at", "$MaxAttempts", "Get-FileHash",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def test_catalog_exposes_one_shared_comfy_service(self):
        catalog = json.loads((comfy_h3.ROOT / "SERVICE_CATALOG.json").read_text(encoding="utf-8"))
        services = [item for item in catalog["services"] if item["id"] == "z-image-comfyui"]
        self.assertEqual(len(services), 1)
        self.assertEqual(services[0]["endpoint"]["port"], 8188)
        self.assertIn("models/minimax-h3-comfyui", services[0]["paths"]["models"])
        self.assertIn("workflows/minimax-h3/quality-t2v-api.json", services[0]["paths"]["workflows"])
        web = (comfy_h3.ROOT / "web/model-manager/app.js").read_text(encoding="utf-8")
        self.assertIn("link.target = '_blank'", web)
        self.assertIn("link.rel = 'noopener'", web)

    def test_default_workflow_is_quality_first_and_native(self):
        graph = comfy_h3.build_workflow("complex shot", seed=7)
        self.assertEqual(graph["1"]["inputs"]["unet_name"], "minimax_h3_fl2va_pruned_int8_convrot.safetensors")
        self.assertEqual(graph["2"]["inputs"]["type"], "minimax")
        self.assertEqual(graph["8"]["inputs"]["sampler_name"], "res_multistep")
        self.assertEqual(graph["9"]["inputs"]["steps"], 25)
        self.assertEqual(graph["11"]["class_type"], "VAEDecodeTiled")
        self.assertEqual(graph["14"]["inputs"]["format.codec.encoding.crf"], 18)
        self.assertNotIn("Lora", json.dumps(graph))
        self.assertNotIn("Cache", json.dumps(graph))

    def test_rejects_invalid_values(self):
        cases = [
            ((" ",), {}),
            (("x" * 24001,), {}),
            (("x",), {"width": 513}),
            (("x",), {"height": 2050}),
            (("x",), {"frames": 123}),
            (("x",), {"frames": 363}),
            (("x",), {"steps": 0}),
            (("x",), {"seed": -1}),
            (("x",), {"reference": "a.png", "first": "b.png"}),
        ]
        for args, kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                comfy_h3.build_workflow(*args, **kwargs)

    def test_input_must_be_project_relative_and_present(self):
        with self.assertRaises(ValueError):
            comfy_h3.build_workflow("x", first="missing.png")
        with self.assertRaises(ValueError):
            comfy_h3.build_workflow("x", first=str(Path.cwd().resolve() / "outside.png"))

    def test_first_last_and_reference_nodes(self):
        with tempfile.TemporaryDirectory(dir=comfy_h3.ROOT / "inputs/comfyui") as folder:
            image = Path(folder) / "key.png"
            image.touch()
            relative = image.relative_to(comfy_h3.ROOT / "inputs/comfyui")
            graph = comfy_h3.build_workflow("x", first=relative, last=relative)
            self.assertEqual(graph["5"]["inputs"]["first_frame"], ["15", 0])
            self.assertEqual(graph["5"]["inputs"]["last_frame"], ["16", 0])
            ref = comfy_h3.build_workflow("<Picture 1> walks", reference=relative)
            self.assertEqual(ref["5"]["class_type"], "MiniMaxH3ReferenceToVideo")
            self.assertEqual(ref["5"]["inputs"]["ref_images.ref_image_0"], ["17", 0])
            self.assertEqual(ref["9"]["inputs"]["scheduler"], "beta")

    @mock.patch("services.comfy_h3.urlopen")
    def test_request_posts_json(self, opened):
        response = mock.MagicMock()
        response.__enter__.return_value = io.StringIO('{"ok": true}')
        opened.return_value = response
        self.assertEqual(comfy_h3.request("http://127.0.0.1:8188", "/prompt", {"x": 1}), {"ok": True})
        request = opened.call_args.args[0]
        self.assertEqual(json.loads(request.data), {"x": 1})

    def test_request_rejects_nonlocal_or_malformed_origins(self):
        for base in (
            "https://127.0.0.1:8188", "http://10.0.0.1:8188",
            "http://u:p@localhost:8188", "http://localhost:8188/path",
            "http://localhost:8188?x=1", "http://localhost:8188/#x",
        ):
            with self.subTest(base=base), self.assertRaises(ValueError):
                comfy_h3.request(base, "/queue")

    @mock.patch("services.comfy_h3.subprocess.run")
    def test_telemetry_survives_nvidia_failure(self, run):
        run.side_effect = OSError()
        sample = comfy_h3.telemetry()
        self.assertEqual(sample["gpu_error"], "OSError")
        self.assertGreater(sample["ram_total_bytes"], 0)

    @mock.patch("services.comfy_h3.subprocess.run")
    def test_telemetry_parses_nvidia_success(self, run):
        run.return_value.stdout = "99, 15000, 16376, 260.1, 70\n"
        sample = comfy_h3.telemetry()
        self.assertEqual(sample["gpu_util_mem_mib_total_mib_watts_celsius"], "99, 15000, 16376, 260.1, 70")

    @mock.patch("services.comfy_h3.request")
    def test_run_refuses_competing_queue(self, request):
        request.return_value = {"queue_running": [[1]], "queue_pending": []}
        with self.assertRaises(RuntimeError):
            comfy_h3.run(comfy_h3.build_workflow("x"))

    @mock.patch("services.comfy_h3.request")
    def test_run_rejects_bad_timing_and_submission(self, request):
        with self.assertRaises(ValueError):
            comfy_h3.run({}, timeout=0)
        request.side_effect = [{"queue_running": [], "queue_pending": []}, {}]
        with tempfile.TemporaryDirectory(dir=comfy_h3.ROOT / "temp") as root:
            with mock.patch.object(comfy_h3, "ROOT", Path(root)), self.assertRaises(RuntimeError):
                comfy_h3.run(comfy_h3.build_workflow("x"))

    def _run_with_history(self, history):
        responses = [
            {"queue_running": [], "queue_pending": []},
            {"prompt_id": "pid-1"},
            {"pid-1": history},
        ]
        with tempfile.TemporaryDirectory(dir=comfy_h3.ROOT / "temp") as root:
            temp_root = Path(root)
            (temp_root / ".agent_history.log").touch()
            output_root = temp_root / "outputs/comfyui"
            output_root.mkdir(parents=True)
            for node in history.get("outputs", {}).values():
                for item in node.get("images", []):
                    if item.get("type") == "output" and item.get("filename"):
                        target = output_root / (item.get("subfolder") or "") / item["filename"]
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.touch()
            with (
                mock.patch.object(comfy_h3, "ROOT", temp_root),
                mock.patch("services.comfy_h3.request", side_effect=responses),
                mock.patch("services.comfy_h3.telemetry", return_value={"time": 1}),
            ):
                folder = comfy_h3.run(comfy_h3.build_workflow("x"), poll=0.01)
                return json.loads((folder / "history.json").read_text(encoding="utf-8"))

    def test_run_persists_success(self):
        history = {"status": {"status_str": "success", "completed": True},
                   "outputs": {"14": {"images": [{"filename": "x.mp4", "type": "output"}]}}}
        saved = self._run_with_history(history)
        self.assertTrue(saved["status"]["completed"])

    def test_output_paths_rejects_escape_and_ignores_nonoutputs(self):
        with self.assertRaises(RuntimeError):
            comfy_h3.output_paths({"outputs": {"1": {"images": [
                {"filename": "outside.mp4", "subfolder": "../../", "type": "output"}
            ]}}})
        self.assertEqual(comfy_h3.output_paths({"outputs": {"1": {"images": [
            {"filename": "preview.mp4", "type": "temp"}, {"type": "output"}
        ]}}}), [])

    def test_run_reports_comfy_error_and_empty_output(self):
        for history in (
            {"status": {"status_str": "error", "completed": False}},
            {"status": {"status_str": "success", "completed": True}, "outputs": {}},
        ):
            with self.subTest(history=history), self.assertRaises(RuntimeError):
                self._run_with_history(history)

    @mock.patch("services.comfy_h3.time.sleep")
    @mock.patch("services.comfy_h3.time.monotonic", side_effect=[0, 0, 2])
    @mock.patch("services.comfy_h3.telemetry", return_value={"time": 1})
    @mock.patch("services.comfy_h3.request")
    def test_run_timeout_does_not_interrupt_other_work(self, request, telemetry, monotonic, sleep):
        request.side_effect = [
            {"queue_running": [], "queue_pending": []},
            {"prompt_id": "pid-timeout"},
            {},
        ]
        with tempfile.TemporaryDirectory(dir=comfy_h3.ROOT / "temp") as root:
            temp_root = Path(root)
            (temp_root / ".agent_history.log").touch()
            with mock.patch.object(comfy_h3, "ROOT", temp_root), self.assertRaises(TimeoutError):
                comfy_h3.run(comfy_h3.build_workflow("x"), timeout=1, poll=0.01)
        self.assertNotIn("/interrupt", [call.args[1] for call in request.call_args_list])

    @mock.patch("services.comfy_h3.run")
    def test_main_supports_dry_run_and_submission(self, run):
        with mock.patch.object(sys, "argv", ["comfy_h3.py", "--dry-run", "--prompt", "x"]), mock.patch("builtins.print"):
            comfy_h3.main()
        with mock.patch.object(sys, "argv", ["comfy_h3.py", "--prompt", "x"]):
            comfy_h3.main()
        run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
