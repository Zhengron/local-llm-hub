from __future__ import annotations

import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_ps(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / script), *args],
        capture_output=True, text=True, timeout=90,
    )


class PinkFluffyDeploymentTests(unittest.TestCase):
    def test_download_and_generator_contract(self) -> None:
        downloader = (ROOT / "Download-PinkFluffyBunnyMiniMaxH3.ps1").read_text(encoding="utf-8")
        generator = (ROOT / "Generate-PinkFluffyBunnyMiniMaxH3.ps1").read_text(encoding="utf-8")
        self.assertIn("1121253992", downloader)
        self.assertIn("Range resume", downloader)
        for marker in ("'--mode','vid_gen'", "--lora-model-dir", "--lora-apply-mode", "0.5"):
            self.assertIn(marker, generator)

    def test_blank_prompt_and_output_escape_are_rejected(self) -> None:
        blank = run_ps("Generate-PinkFluffyBunnyMiniMaxH3.ps1", "-Prompt", "   ")
        self.assertNotEqual(blank.returncode, 0)
        self.assertIn("Prompt cannot be empty", blank.stderr)
        escape = run_ps("Generate-PinkFluffyBunnyMiniMaxH3.ps1", "-Prompt", "test", "-Output", "..\\outside.webm")
        self.assertNotEqual(escape.returncode, 0)
        self.assertIn("inside the project directory", escape.stderr)

    def test_catalog_identity_exists(self) -> None:
        import json
        catalog = json.loads((ROOT / "SERVICE_CATALOG.json").read_text(encoding="utf-8"))
        service = next(x for x in catalog["services"] if x["id"] == "minimax-h3-pinkfluffy")
        self.assertEqual(service["lifecycle"]["command_script"], "Generate-PinkFluffyBunnyMiniMaxH3.ps1")
        self.assertIn("minimax-h3", service["runtime"]["conflicts_with"])
