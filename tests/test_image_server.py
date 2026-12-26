from __future__ import annotations

import base64
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from services import image_server as server


class ImageServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(server.app)
        self.original_pipeline = server._pipeline

    def tearDown(self) -> None:
        server._pipeline = self.original_pipeline
        self.client.close()

    def test_size_validation_covers_bounds_and_shape(self) -> None:
        self.assertEqual(server.ImageRequest(model="sd-turbo", prompt="x", size="768x432").size, "768x432")
        for value in ("bad", "128x256", "1024x1024", "257x256"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                server.ImageRequest(model="sd-turbo", prompt="x", size=value)

    def test_health_reports_runtime_state(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertIn(response.json()["status"], {"ok", "degraded"})
        self.assertEqual(response.json()["model"], server.MODEL_ID)

        fake_torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True))
        with patch.dict(sys.modules, {"torch": fake_torch}):
            self.assertEqual(server.health()["status"], "ok")

    def test_pipeline_loads_once_with_cpu_offload(self) -> None:
        pipeline = Mock()
        loader = Mock()
        loader.from_pretrained.return_value = pipeline
        fake_torch = types.SimpleNamespace(
            cuda=types.SimpleNamespace(is_available=lambda: True),
            float16="float16",
        )
        fake_diffusers = types.SimpleNamespace(AutoPipelineForText2Image=loader)
        with tempfile.TemporaryDirectory() as directory, patch.object(server, "MODEL_SOURCE", directory), patch.object(
            server, "CPU_OFFLOAD", True
        ), patch.dict(sys.modules, {"torch": fake_torch, "diffusers": fake_diffusers}):
            server._pipeline = None
            self.assertIs(server.get_pipeline(), pipeline)
            self.assertIs(server.get_pipeline(), pipeline)
        loader.from_pretrained.assert_called_once_with(
            directory,
            torch_dtype="float16",
            variant="fp16",
            use_safetensors=True,
            local_files_only=True,
        )
        pipeline.set_progress_bar_config.assert_called_once_with(disable=True)
        pipeline.enable_model_cpu_offload.assert_called_once_with()

    def test_pipeline_gpu_mode_and_cuda_guard(self) -> None:
        pipeline = Mock()
        loader = Mock()
        loader.from_pretrained.return_value = pipeline
        fake_diffusers = types.SimpleNamespace(AutoPipelineForText2Image=loader)
        cuda = types.SimpleNamespace(is_available=lambda: True)
        fake_torch = types.SimpleNamespace(cuda=cuda, float16="float16")
        with patch.object(server, "MODEL_SOURCE", "remote/model"), patch.object(
            server, "CPU_OFFLOAD", False
        ), patch.dict(sys.modules, {"torch": fake_torch, "diffusers": fake_diffusers}):
            server._pipeline = None
            self.assertIs(server.get_pipeline(), pipeline)
        pipeline.to.assert_called_once_with("cuda")
        self.assertFalse(loader.from_pretrained.call_args.kwargs["local_files_only"])

        fake_torch.cuda = types.SimpleNamespace(is_available=lambda: False)
        with patch.dict(sys.modules, {"torch": fake_torch, "diffusers": fake_diffusers}):
            server._pipeline = None
            with self.assertRaisesRegex(RuntimeError, "CUDA is required"):
                server.get_pipeline()

    def test_pipeline_observes_cache_populated_while_waiting(self) -> None:
        cached = object()

        class LockThatPopulates:
            def __enter__(self):
                server._pipeline = cached

            def __exit__(self, *_args):
                return False

        server._pipeline = None
        with patch.object(server, "_pipeline_lock", LockThatPopulates()):
            self.assertIs(server.get_pipeline(), cached)

    def test_generate_rejects_unknown_model(self) -> None:
        response = self.client.post("/v1/images/generations", json={"model": "unknown", "prompt": "x"})
        self.assertEqual(response.status_code, 422)

    def test_generate_returns_png(self) -> None:
        image = Image.new("RGB", (8, 8), "red")
        pipeline = Mock(return_value=Mock(images=[image]))
        with patch.object(server, "get_pipeline", return_value=pipeline):
            response = self.client.post(
                "/v1/images/generations",
                json={"model": "sd-turbo", "prompt": "red square", "size": "256x256"},
            )
        self.assertEqual(response.status_code, 200)
        decoded = base64.b64decode(response.json()["data"][0]["b64_json"])
        self.assertEqual(Image.open(io.BytesIO(decoded)).format, "PNG")
        pipeline.assert_called_once()

    def test_generate_converts_runtime_error_to_503(self) -> None:
        with patch.object(server, "get_pipeline", side_effect=RuntimeError("offline")):
            response = self.client.post(
                "/v1/images/generations",
                json={"model": "sd-turbo", "prompt": "x", "size": "256x256"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertIn("offline", response.text)


if __name__ == "__main__":
    unittest.main()
