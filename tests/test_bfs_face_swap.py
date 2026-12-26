from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_powershell(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "Generate-BFSHeadSwap.ps1"),
            *arguments,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


class BfsFaceSwapTests(unittest.TestCase):
    def test_workflow_uses_qwen21_core_nodes_and_correct_image_order(self) -> None:
        workflow = json.loads(
            (ROOT / "workflows" / "bfs-head-swap-qwen21-api.json").read_text(encoding="utf-8")
        )
        self.assertEqual(workflow["1"]["class_type"], "UNETLoader")
        self.assertEqual(
            workflow["1"]["inputs"]["unet_name"],
            "qwen_image_2.1_int8_convrot.safetensors",
        )
        self.assertEqual(workflow["2"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(
            workflow["2"]["inputs"]["lora_name"],
            "bfs_head_v1.1_qwen_2.1.safetensors",
        )
        self.assertEqual(workflow["3"]["class_type"], "QwenImage21Cache")
        self.assertEqual(workflow["8"]["class_type"], "TextEncodeQwenImage21")
        self.assertNotIn("images", workflow["8"]["inputs"])
        self.assertEqual(workflow["8"]["inputs"]["images.image_1"], ["6", 0])
        self.assertEqual(workflow["8"]["inputs"]["images.image_2"], ["7", 0])
        self.assertEqual(workflow["9"]["inputs"]["latent_image"], ["12", 0])
        self.assertEqual(workflow["9"]["inputs"]["cfg"], 1.0)
        self.assertEqual(workflow["12"]["class_type"], "EmptyLatentImage")
        forbidden = {"ImageResizeKJv2", "Image Comparer (rgthree)", "SetNode", "GetNode"}
        self.assertFalse(forbidden.intersection(node["class_type"] for node in workflow.values()))

    def test_download_is_revision_pinned_and_hashed(self) -> None:
        downloader = (ROOT / "Download-Models.ps1").read_text(encoding="utf-8")
        checksum = (ROOT / "MODEL_SHA256SUMS.txt").read_text(encoding="utf-8")
        self.assertIn("'BFSFaceSwap'", downloader)
        self.assertIn("d956935e63f3bdcbfbb3ed60c6fc042c8458d99a", downloader)
        self.assertIn("bfs_head_v1.1_qwen_2.1.safetensors", downloader)
        self.assertIn("qwen_image_2.1_int8_convrot.safetensors", downloader)
        self.assertIn("d1d748d5601077f3b6d05766f6823510e901970d916afa404a97e85dc92fa88e", downloader)
        self.assertIn("cb74113cb03faecd79611b01fd7fd642f0aa60d6f0b95086abee214d75eaa57d", downloader)
        self.assertIn("D1D748D5601077F3B6D05766F6823510E901970D916AFA404A97E85DC92FA88E", checksum)
        self.assertIn("CB74113CB03FAECD79611B01FD7FD642F0AA60D6F0B95086ABEE214D75EAA57D", checksum)

    def test_generator_enforces_consent_before_touching_inputs(self) -> None:
        result = run_powershell(
            "-TargetImage", "missing-target.png", "-ReferenceHeadImage", "missing-reference.png"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ConsentConfirmed is required", result.stderr)

    def test_generator_rejects_non_loopback_endpoint(self) -> None:
        result = run_powershell(
            "-TargetImage", "missing-target.png",
            "-ReferenceHeadImage", "missing-reference.png",
            "-ConsentConfirmed",
            "-BaseUri", "http://192.0.2.1:8191",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("loopback HTTP address", result.stderr)

    def test_generator_rejects_invalid_resolution_before_file_access(self) -> None:
        result = run_powershell(
            "-TargetImage", "missing-target.png",
            "-ReferenceHeadImage", "missing-reference.png",
            "-ConsentConfirmed",
            "-Width", "1000",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("multiples of 32", result.stderr)

    def test_generator_cleans_exact_staged_inputs(self) -> None:
        script = (ROOT / "Generate-BFSHeadSwap.ps1").read_text(encoding="utf-8")
        self.assertIn("Copy-Item -LiteralPath $TargetPath", script)
        self.assertIn("inputs\\qwen-image-2.1", script)
        self.assertIn("finally {", script)
        self.assertIn("Remove-Item -LiteralPath $TargetStagedPath", script)
        self.assertIn("Remove-Item -LiteralPath $ReferenceStagedPath", script)
        self.assertNotIn("Remove-Item *", script)
        self.assertIn("[System.Text.Encoding]::UTF8.GetBytes($Body)", script)
        self.assertIn("[ValidateSet('OfficialInt8', 'Q4KM')]", script)
        self.assertIn("$Workflow.'1'.class_type = 'UnetLoaderGGUF'", script)
        self.assertIn("Required BFS asset is missing", script)


if __name__ == "__main__":
    unittest.main()
