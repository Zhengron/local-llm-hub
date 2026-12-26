from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from lib import model_download
from lib.model_download import MODELS, PROVIDERS, download_model


class ModelDownloadTests(unittest.TestCase):
    def test_fallback_order_and_active_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            calls: list[str] = []

            def fail(provider: str):
                def handler(model_id: str, target: Path, cache: Path) -> None:
                    calls.append(provider)
                    self.assertTrue(cache.is_dir())
                    raise RuntimeError(f"{provider} unavailable")

                return handler

            def succeed(model_id: str, target: Path, cache: Path) -> None:
                calls.append("huggingface")
                (target / "model.bin").write_bytes(b"ok")

            provider, target = download_model(
                root,
                MODELS["voxcpm2"],
                {
                    "modelscope": fail("modelscope"),
                    "hf-mirror": fail("hf-mirror"),
                    "huggingface": succeed,
                },
            )
            self.assertEqual(calls, list(PROVIDERS))
            self.assertEqual(provider, "huggingface")
            self.assertEqual(target, root / "models" / "voxcpm2" / "huggingface")
            active = json.loads((root / "models" / "voxcpm2" / "active.json").read_text(encoding="utf-8"))
            self.assertEqual(active["provider"], "huggingface")
            self.assertEqual(active["path"], "models/voxcpm2/huggingface")

    def test_failed_provider_files_are_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def partial_failure(model_id: str, target: Path, cache: Path) -> None:
                (target / "partial.bin").write_bytes(b"partial")
                raise RuntimeError("interrupted")

            def mirror_success(model_id: str, target: Path, cache: Path) -> None:
                (target / "model.bin").write_bytes(b"mirror")

            provider, _ = download_model(
                root,
                MODELS["cosyvoice3"],
                {
                    "modelscope": partial_failure,
                    "hf-mirror": mirror_success,
                    "huggingface": lambda *_: self.fail("native HF should not run"),
                },
            )
            self.assertEqual(provider, "hf-mirror")
            self.assertEqual((root / "models/cosyvoice3/modelscope/partial.bin").read_bytes(), b"partial")
            self.assertEqual((root / "models/cosyvoice3/hf-mirror/model.bin").read_bytes(), b"mirror")

    def test_existing_payload_is_reused_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            existing = root / "models/voxcpm2/modelscope/model.bin"
            existing.parent.mkdir(parents=True)
            existing.write_bytes(b"existing")
            provider, target = download_model(
                root,
                MODELS["voxcpm2"],
                {name: lambda *_: self.fail("handler must not run") for name in PROVIDERS},
            )
            self.assertEqual(provider, "modelscope")
            self.assertEqual(target, existing.parent)

    def test_all_provider_errors_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            handlers = {
                name: (lambda provider: lambda *_: (_ for _ in ()).throw(RuntimeError(provider)))(name)
                for name in PROVIDERS
            }
            with self.assertRaisesRegex(RuntimeError, "modelscope.*hf-mirror.*huggingface"):
                download_model(Path(temporary), MODELS["voxcpm2"], handlers)

    def test_provider_adapters_and_empty_download_guard(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            model = mock.Mock()
            hf = mock.Mock()
            modules = {
                "modelscope": mock.Mock(),
                "modelscope.hub": mock.Mock(),
                "modelscope.hub.snapshot_download": SimpleNamespace(snapshot_download=model),
                "huggingface_hub": SimpleNamespace(snapshot_download=hf),
            }
            with mock.patch.dict("sys.modules", modules):
                model_download._download_modelscope("a/b", root / "ms", root / "cache-ms")
                model_download._download_huggingface("a/b", root / "hf", root / "cache-hf", "https://hf-mirror.com")
            model.assert_called_once()
            hf.assert_called_once_with(repo_id="a/b", local_dir=str(root / "hf"), cache_dir=str(root / "cache-hf"), endpoint="https://hf-mirror.com")
            handlers = model_download.provider_handlers()
            self.assertEqual(set(handlers), set(PROVIDERS))
            with self.assertRaisesRegex(RuntimeError, "completed without model files"):
                download_model(root, MODELS["voxcpm2"], {name: lambda *_: None for name in PROVIDERS})

    def test_main_handles_single_and_all_models(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for selection, expected in (("voxcpm2", 1), ("all", 2)):
                calls = []
                with mock.patch.object(model_download, "parse_args", return_value=SimpleNamespace(root=root, model=selection)), mock.patch.object(model_download, "download_model", side_effect=lambda path, spec: ("modelscope", path / "models" / spec.key / "modelscope")) as download, mock.patch("builtins.print") as output:
                    self.assertEqual(model_download.main(), 0)
                    calls.extend(download.call_args_list)
                    self.assertEqual(output.call_count, expected)
                self.assertEqual(len(calls), expected)

    def test_parse_args_rejects_unknown_model(self) -> None:
        with mock.patch("sys.argv", ["model_download.py", "--root", ".", "--model", "unknown"]):
            with self.assertRaises(SystemExit):
                model_download.parse_args()


if __name__ == "__main__":
    unittest.main()
