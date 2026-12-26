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


class RavenDeploymentTests(unittest.TestCase):
    def test_scripts_declare_upstream_runtime_boundary(self) -> None:
        downloader = (ROOT / "Download-RavenMiniMaxH3.ps1").read_text(encoding="utf-8")
        probe = (ROOT / "Test-RavenMiniMaxH3.ps1").read_text(encoding="utf-8")
        self.assertIn("5057484112", downloader)
        self.assertIn("Range resume", downloader)
        self.assertIn("stable-diffusion.cpp", probe)
        self.assertIn("Linux RAVEN runtime", probe)

    def test_metadata_probe(self) -> None:
        result = run_ps("Test-RavenMiniMaxH3.ps1", "-MetadataOnly")
        adapter = ROOT / "models" / "minimax-h3-raven" / "minimax_h3_raven_streaming_lora_4nfe_preview.safetensors"
        if adapter.is_file():
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("metadata valid", result.stdout)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("adapter is missing", result.stderr)

    def test_hash_is_recorded_in_integrity_baseline(self) -> None:
        sums = (ROOT / "MODEL_SHA256SUMS.txt").read_text(encoding="utf-8")
        self.assertIn("99DE2E6B1FF69C49C3CA4B1126E5679409037FD2CCD0442B8323DC310D328F30", sums)

    def test_default_probe_never_claims_generation_support(self) -> None:
        adapter = ROOT / "models" / "minimax-h3-raven" / "minimax_h3_raven_streaming_lora_4nfe_preview.safetensors"
        if not adapter.is_file():
            self.skipTest("RAVEN adapter has not been downloaded")
        result = run_ps("Test-RavenMiniMaxH3.ps1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not deployable", result.stderr)
