from __future__ import annotations

import subprocess
import sys
import unittest
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent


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
        timeout=30,
    )


class DeploymentLayoutTests(unittest.TestCase):
    def test_required_scripts_exist_and_are_nonempty(self) -> None:
        for name in (
            "Start-Qwen.ps1",
            "Start-SDTurbo.ps1",
            "Start-QwenTTS.ps1",
            "Install-Whisper.ps1",
            "Start-Whisper.ps1",
            "requirements-whisper.txt",
            "Start-ServiceStack.ps1",
            "Stop-ServiceStack.ps1",
            "Start-LocalModel.ps1",
            "Stop-LocalModel.ps1",
            "Test-LocalModel.ps1",
            "Get-LocalModelCatalog.ps1",
            "SERVICE_CATALOG.json",
            "SERVICE_CATALOG.schema.json",
            "LOCAL_MODEL_STANDARD.md",
            "lib/LocalModel.Common.ps1",
            "lib/Invoke-LocalModelService.ps1",
            "Generate-MiniMaxH3.ps1",
            "Generate-AfterMidnight.ps1",
            "Generate-DasiwaMiniMaxH3.ps1",
            "Download-RavenMiniMaxH3.ps1",
            "Test-RavenMiniMaxH3.ps1",
            "Download-PinkFluffyBunnyMiniMaxH3.ps1",
            "Generate-PinkFluffyBunnyMiniMaxH3.ps1",
            "Download-Dasiwa.ps1",
            "Download-Models.ps1",
            "Smoke-Test.ps1",
            "Start-ComfyUI.ps1",
            "Download-ComfyH3.ps1",
            "services/comfy_h3.py",
            "Generate-ZImage.ps1",
            "Generate-QwenImage21.ps1",
            "Generate-BFSHeadSwap.ps1",
            "Start-QwenImage21-ComfyUI.ps1",
            "services/comfyui_runtime.py",
            "QwenImage21-Extra-Model-Paths.yaml",
            "ComfyUI-Extra-Model-Paths.yaml",
            "workflows/z-image-turbo-api.json",
            "workflows/qwen-image-2.1-t2i-api.json",
            "workflows/bfs-head-swap-qwen21-api.json",
            "workflows/minimax-h3/quality-t2v-api.json",
            "DISCUSSION_AND_DECISIONS.md",
            "QUICK_OPERATIONS.md",
            "README.md",
            "OPERATIONS.md",
            "TASK_HANDOFF.md",
            "docs/research/models/MINIMAX_H3_MAX.md",
            "docs/research/models/MINIMAX_H3_RAVEN.md",
            "docs/research/models/SEXGOD1979_MODEL_SURVEY.md",
            "docs/research/models/INFINITE_TV_H3_MAX.md",
            "ROADMAP.md",
        ):
            path = ROOT / name
            with self.subTest(path=path):
                self.assertTrue(path.is_file())
                self.assertGreater(path.stat().st_size, 0)

    def test_local_model_standard_enforces_central_ownership(self) -> None:
        text = (ROOT / "LOCAL_MODEL_STANDARD.md").read_text(encoding="utf-8")
        for marker in (
            "唯一管理根目录",
            "业务仓库不得保存模型权重",
            "SERVICE_CATALOG.json",
            "Start-LocalModel.ps1",
            "新模型接入清单",
            "MODEL_SHA256SUMS.txt",
            "不得遗留孤儿进程",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def test_operations_manual_covers_recovery_and_acceptance(self) -> None:
        text = (ROOT / "OPERATIONS.md").read_text(encoding="utf-8")
        for marker in (
            "01a05268-cf3a-71b0-a387-9df2bf0f9983",
            "Download-Models.ps1",
            "MODEL_SHA256SUMS.txt",
            "Smoke-Test.ps1 -Qwen",
            "Start-ComfyUI.ps1",
            "Generate-ZImage.ps1",
            "Smoke-Test.ps1 -ComfyUI",
            "Z-Image Turbo Int8",
            "POST /prompt",
            "taskkill.exe /PID $serverPid /T /F",
            "标准验收流程",
            "故障排查",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def test_handoff_links_the_operations_manual(self) -> None:
        text = (ROOT / "TASK_HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("01a05268-cf3a-71b0-a387-9df2bf0f9983", text)
        self.assertIn("[OPERATIONS.md](OPERATIONS.md)", text)
        self.assertIn("[DISCUSSION_AND_DECISIONS.md](DISCUSSION_AND_DECISIONS.md)", text)

    def test_h3_max_research_prevents_false_local_deployment(self) -> None:
        text = (ROOT / "docs" / "research" / "models" / "MINIMAX_H3_MAX.md").read_text(encoding="utf-8")
        for marker in (
            "当前不能下载并部署到本机",
            "minimax/h3-max/text-to-video",
            "minimax/h3-max/image-to-video",
            "不等于“MiniMax H3 Max 已开放权重”",
            "不把基础 H3 GGUF 重命名成 H3 Max",
            "1344x768",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

        catalog = json.loads((ROOT / "SERVICE_CATALOG.json").read_text(encoding="utf-8"))
        service_ids = {service["id"] for service in catalog["services"]}
        self.assertNotIn("minimax-h3-max", service_ids)

    def test_infinite_tv_h3_max_handoff_is_actionable(self) -> None:
        text = (ROOT / "docs" / "research" / "models" / "INFINITE_TV_H3_MAX.md").read_text(encoding="utf-8")
        for marker in (
            "不是 FAL 官方仓库，也不是 H3 Max 权重或本地推理实现",
            "fal-ai/ltx-2.3/image-to-video/fast",
            "minimax/h3-max/image-to-video",
            "X-Fal-Target-Url",
            "任何能访问该代理的人",
            "$288",
            "Mock-first",
            "H3MaxProvider",
            "不要运行上游 dashboard 代理",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def test_discussion_document_preserves_key_decisions(self) -> None:
        text = (ROOT / "DISCUSSION_AND_DECISIONS.md").read_text(encoding="utf-8")
        for marker in (
            "request (8224 tokens) exceeds the available context size (8192 tokens)",
            "CPU 卸载",
            "SD3.5 Medium",
            "FLUX 不是 LoRA",
            "Black Forest Labs",
            "通义 Wan",
            "ComfyUI 到底是什么",
            "Z-Image-Turbo INT8/FP8",
            "3.92 seconds",
            "新会话最短接续提示",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def test_quick_operations_covers_all_runtime_modes(self) -> None:
        text = (ROOT / "QUICK_OPERATIONS.md").read_text(encoding="utf-8")
        for marker in (
            "Start-ServiceStack.ps1",
            "Stop-ServiceStack.ps1",
            "Start-Qwen.ps1",
            "Start-ComfyUI.ps1",
            "Generate-ZImage.ps1",
            "Generate-MiniMaxH3.ps1",
            "8000,7861,9880,8080,8188",
            "request (8224 tokens) exceeds the available context size (8192 tokens)",
            "新会话接续模板",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def test_qwen_server_is_localhost_only(self) -> None:
        text = (ROOT / "Start-Qwen.ps1").read_text(encoding="utf-8")
        self.assertIn("--host '127.0.0.1'", text)
        self.assertIn("--cors-origins", text)
        self.assertNotIn("--host '0.0.0.0'", text)

    def test_retired_qwen_q2_is_not_exposed_as_a_service(self) -> None:
        catalog = json.loads((ROOT / "SERVICE_CATALOG.json").read_text(encoding="utf-8"))
        self.assertNotIn("qwen-multimodal", {item["id"] for item in catalog["services"]})
        self.assertEqual(catalog["profiles"]["auto-video"][0], "qwen-text")
        self.assertFalse((ROOT / "models" / "qwen3.8-multimodal" / "Qwen3.8-27B-UD-Q2_K_XL.gguf").exists())

    def test_central_api_services_are_localhost_only(self) -> None:
        expected = {
            "Start-Qwen.ps1": "--host '127.0.0.1'",
            "Start-SDTurbo.ps1": "services\\image_server.py",
            "Start-QwenTTS.ps1": "--host 127.0.0.1",
            "Start-Whisper.ps1": "--host 127.0.0.1",
        }
        for name, marker in expected.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(name=name):
                self.assertIn(marker, text)
                self.assertNotIn("0.0.0.0", text)

    def test_central_service_manager_owns_only_model_processes(self) -> None:
        start = (ROOT / "Start-ServiceStack.ps1").read_text(encoding="utf-8")
        stop = (ROOT / "Stop-ServiceStack.ps1").read_text(encoding="utf-8")
        for marker in ("qwen-text", "sd-turbo", "qwen3-tts", "faster-whisper"):
            self.assertIn(marker, start)
            self.assertIn(marker, stop)
        self.assertIn("Start-LocalModel.ps1", start)
        self.assertIn("Stop-LocalModel.ps1", start)
        self.assertIn("Stop-LocalModel.ps1", stop)
        self.assertIn("Service stack stop completed with failures", stop)
        self.assertNotIn("taskkill.exe", start)
        self.assertNotIn("taskkill.exe", stop)

    def test_migrated_model_layout_is_complete(self) -> None:
        expected = {
            ROOT / "models" / "qwen3.8-multimodal" / "mmproj-F16.gguf": 927607488,
            ROOT / "models" / "sd-turbo" / "unet" / "diffusion_pytorch_model.fp16.safetensors": 1731904736,
            ROOT / "models" / "qwen3-tts" / "Qwen3-TTS-12Hz-1___7B-CustomVoice": 0,
            ROOT / "models" / "qwen3-tts" / "Qwen3-TTS-12Hz-1.7B-Base": 0,
        }
        for path, size in expected.items():
            with self.subTest(path=path):
                if size:
                    self.assertTrue(path.is_file())
                    self.assertEqual(path.stat().st_size, size)
                else:
                    self.assertTrue(path.is_dir())

    def test_smoke_test_repairs_duplicate_path_keys(self) -> None:
        text = (ROOT / "Smoke-Test.ps1").read_text(encoding="utf-8")
        self.assertIn("function Repair-ProcessPathEnvironment", text)
        self.assertIn("SetEnvironmentVariable('Path'", text)
        self.assertLess(
            text.index("Repair-ProcessPathEnvironment", text.index("if ($Qwen)")),
            text.index("Start-Process"),
        )

    def test_smoke_test_fails_when_process_cleanup_fails(self) -> None:
        text = (ROOT / "Smoke-Test.ps1").read_text(encoding="utf-8")
        self.assertIn("$CleanupExitCode = $LASTEXITCODE", text)
        self.assertIn("if ($CleanupExitCode -ne 0)", text)
        self.assertIn("Failed to stop Qwen smoke server", text)
        self.assertIn("$Process.WaitForExit(10000)", text)

    def test_minimax_output_cannot_escape_project(self) -> None:
        text = (ROOT / "Generate-MiniMaxH3.ps1").read_text(encoding="utf-8")
        self.assertIn("Output must remain inside the project directory", text)
        self.assertIn("OrdinalIgnoreCase", text)

    def test_minimax_required_flags_are_present(self) -> None:
        text = (ROOT / "Generate-MiniMaxH3.ps1").read_text(encoding="utf-8")
        for flag in (
            "--mode vid_gen",
            "--cfg-scale 1.0",
            "--backend 'te=cpu'",
            "--offload-to-cpu",
            "--diffusion-fa",
        ):
            with self.subTest(flag=flag):
                self.assertIn(flag, text)

    def test_minimax_rejects_blank_prompt(self) -> None:
        result = run_powershell("Generate-MiniMaxH3.ps1", "-Prompt", "   ")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Prompt cannot be empty or whitespace", result.stderr)

    def test_minimax_rejects_output_outside_project(self) -> None:
        result = run_powershell(
            "Generate-MiniMaxH3.ps1",
            "-Prompt",
            "test",
            "-Output",
            "..\\outside.webm",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Output must remain inside the project directory", result.stderr)

    def test_minimax_rejects_unsupported_output_extension(self) -> None:
        result = run_powershell(
            "Generate-MiniMaxH3.ps1",
            "-Prompt",
            "test",
            "-Output",
            "outputs\\bad.txt",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Output must use .webm, .avi, or .webp", result.stderr)

    def test_qwen_rejects_invalid_context(self) -> None:
        result = run_powershell("Start-Qwen.ps1", "-ContextSize", "1")
        self.assertNotEqual(result.returncode, 0)

    def test_zimage_scripts_are_localhost_only(self) -> None:
        start_text = (ROOT / "Start-ComfyUI.ps1").read_text(encoding="utf-8")
        generate_text = (ROOT / "Generate-ZImage.ps1").read_text(encoding="utf-8")
        self.assertIn("'--listen', '127.0.0.1'", start_text)
        self.assertIn("--disable-api-nodes", start_text)
        self.assertIn("--disable-all-custom-nodes", start_text)
        self.assertNotIn("'--listen', '0.0.0.0'", start_text)
        self.assertIn("BaseUri must be a loopback HTTP address", generate_text)

    def test_zimage_api_workflow_uses_official_int8_stack(self) -> None:
        workflow = json.loads(
            (ROOT / "workflows" / "z-image-turbo-api.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            workflow["1"]["inputs"]["unet_name"],
            "z_image_turbo_int8_convrot.safetensors",
        )
        self.assertEqual(workflow["2"]["inputs"]["clip_name"], "qwen_3_4b_fp8_mixed.safetensors")
        self.assertEqual(workflow["2"]["inputs"]["type"], "lumina2")
        self.assertEqual(workflow["8"]["inputs"]["sampler_name"], "res_multistep")
        self.assertEqual(workflow["8"]["inputs"]["cfg"], 1.0)
        self.assertEqual(workflow["8"]["inputs"]["steps"], 8)

    def test_zimage_rejects_blank_prompt(self) -> None:
        result = run_powershell("Generate-ZImage.ps1", "-Prompt", "   ")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Prompt cannot be empty or whitespace", result.stderr)

    def test_zimage_rejects_non_multiple_dimensions(self) -> None:
        result = run_powershell(
            "Generate-ZImage.ps1", "-Prompt", "test", "-Width", "513"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("multiples of 16", result.stderr)

    def test_zimage_rejects_non_loopback_api(self) -> None:
        result = run_powershell(
            "Generate-ZImage.ps1",
            "-Prompt",
            "test",
            "-BaseUri",
            "http://192.168.1.10:8188",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("loopback HTTP address", result.stderr)

    def test_download_script_has_zimage_group_and_resume_fallback(self) -> None:
        text = (ROOT / "Download-Models.ps1").read_text(encoding="utf-8")
        for marker in (
            "'ZImage'",
            "z_image_turbo_int8_convrot.safetensors",
            "qwen_3_4b_fp8_mixed.safetensors",
            "--continue-at",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def test_comfyui_smoke_cleans_up_process_tree_and_port(self) -> None:
        text = (ROOT / "Smoke-Test.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$ComfyUI", text)
        self.assertIn("taskkill.exe /PID $Process.Id /T /F", text)
        self.assertIn("ComfyUI smoke port $Port is still in use after cleanup", text)

    def test_zimage_model_files_are_complete(self) -> None:
        expected = {
            ROOT / "models" / "z-image" / "diffusion_models" / "z_image_turbo_int8_convrot.safetensors": 6201001296,
            ROOT / "models" / "z-image" / "text_encoders" / "qwen_3_4b_fp8_mixed.safetensors": 5631994051,
            ROOT / "models" / "z-image" / "vae" / "ae.safetensors": 335304388,
        }
        for path, size in expected.items():
            with self.subTest(path=path):
                self.assertTrue(path.is_file())
                self.assertEqual(path.stat().st_size, size)

    def test_zimage_hashes_are_in_integrity_baseline(self) -> None:
        text = (ROOT / "MODEL_SHA256SUMS.txt").read_text(encoding="utf-8")
        for digest in (
            "BE517EBD47C912A5626A588E1AEEA43E6BE4A43C0CDCD2B48A2A780D9F358635",
            "72450B19758172C5A7273CF7DE729D1C17E7F434A104A00167624CBA94F68F15",
            "AFC8E28272CD15DB3919BACDB6918CE9C1ED22E96CB12C4D5ED0FBA823529E38",
        ):
            with self.subTest(digest=digest):
                self.assertIn(digest, text)

    def test_comfyui_runtime_version_is_pinned(self) -> None:
        version_text = (ROOT / "tools" / "ComfyUI" / "comfyui_version.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('__version__ = "0.34.0"', version_text)

    def test_qwen_image_21_isolated_runtime_and_workflow(self) -> None:
        version_text = (ROOT / "tools" / "ComfyUI-Qwen21" / "comfyui_version.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('__version__ = "0.37.0"', version_text)
        workflow = json.loads(
            (ROOT / "workflows" / "qwen-image-2.1-t2i-api.json").read_text(encoding="utf-8")
        )
        self.assertEqual(workflow["1"]["class_type"], "UnetLoaderGGUF")
        self.assertEqual(workflow["1"]["inputs"]["unet_name"], "qwen-image-2.1-Q4_K_M.gguf")
        self.assertEqual(workflow["2"]["inputs"]["type"], "qwen_image")
        self.assertEqual(workflow["4"]["class_type"], "TextEncodeQwenImage21")
        self.assertEqual(workflow["6"]["inputs"]["cfg"], 1.0)
        self.assertEqual(workflow["6"]["inputs"]["sampler_name"], "euler")

    def test_qwen_image_21_scripts_are_loopback_only_and_validate_dimensions(self) -> None:
        start = (ROOT / "Start-QwenImage21-ComfyUI.ps1").read_text(encoding="utf-8")
        generate = (ROOT / "Generate-QwenImage21.ps1").read_text(encoding="utf-8")
        self.assertIn("'--listen', '127.0.0.1'", start)
        self.assertIn("--disable-api-nodes", start)
        self.assertIn("qwen-image-2-1.runtime.pid", start)
        self.assertIn("qwen-image-2-1.control-token", start)
        self.assertIn("LOCAL_COMFY_CONTROL_TOKEN", start)
        self.assertIn("services\\comfyui_runtime.py", start)
        self.assertIn("BaseUri must be a loopback HTTP address", generate)
        self.assertIn("[System.Text.Encoding]::UTF8.GetBytes($Body)", generate)
        blank = run_powershell("Generate-QwenImage21.ps1", "-Prompt", "   ")
        self.assertNotEqual(blank.returncode, 0)
        self.assertIn("Prompt cannot be empty", blank.stderr)
        dimensions = run_powershell(
            "Generate-QwenImage21.ps1", "-Prompt", "test", "-Width", "1000"
        )
        self.assertNotEqual(dimensions.returncode, 0)
        self.assertIn("multiples of 32", dimensions.stderr)

    def test_qwen_image_21_downloads_are_pinned_and_hashed(self) -> None:
        text = (ROOT / "Download-Models.ps1").read_text(encoding="utf-8")
        for marker in (
            "'QwenImage21'",
            "qwen-image-2.1-Q4_K_M.gguf",
            "833439e91bc1152d28f37aa198c7f6f4218b7de95754c2f7a318a2422ab4b2f8",
            "qwen3vl_8b_int8_convrot.safetensors",
            "qwen_image_2.1_vae_bf16.safetensors",
            "lib\\download_file.py",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)

    def test_runtime_binaries_load(self) -> None:
        cases = (
            (ROOT / "tools" / "llama.cpp" / "llama-server.exe", "0.3.0"),
            (ROOT / "tools" / "stable-diffusion.cpp" / "sd-cli.exe", "0a565f2"),
        )
        for executable, marker in cases:
            with self.subTest(executable=executable):
                self.assertTrue(executable.is_file())
                result = subprocess.run(
                    [str(executable), "--version"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertIn(marker, result.stdout + result.stderr)


if __name__ == "__main__":
    suite = unittest.TestSuite()
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(DeploymentLayoutTests))
    suite.addTests(unittest.defaultTestLoader.discover(str(ROOT / "tests")))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
