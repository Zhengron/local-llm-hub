import base64
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.image_server import MODEL_ID, app


class ImageServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()

    def test_request_validation_and_unknown_model(self) -> None:
        payload = {"model": MODEL_ID, "prompt": "frame", "size": "255x256"}
        self.assertEqual(self.client.post("/v1/images/generations", json=payload).status_code, 422)
        payload["size"] = "1024x1024"
        self.assertEqual(self.client.post("/v1/images/generations", json=payload).status_code, 422)
        payload.update({"size": "512x512", "model": "unknown"})
        self.assertEqual(self.client.post("/v1/images/generations", json=payload).status_code, 422)

    def test_generation_returns_openai_compatible_base64(self) -> None:
        class FakeImage:
            def save(self, buffer, **_kwargs):
                buffer.write(b"fake-png")

        class FakePipeline:
            def __call__(self, **kwargs):
                self.kwargs = kwargs
                return type("Result", (), {"images": [FakeImage()]})()

        pipeline = FakePipeline()
        with patch("services.image_server.get_pipeline", return_value=pipeline):
            response = self.client.post(
                "/v1/images/generations",
                json={"model": MODEL_ID, "prompt": "cinematic frame", "size": "768x432"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(base64.b64decode(response.json()["data"][0]["b64_json"]), b"fake-png")
        self.assertEqual(pipeline.kwargs["width"], 768)
        self.assertEqual(pipeline.kwargs["height"], 432)

    def test_runtime_failure_is_service_unavailable(self) -> None:
        for error in (RuntimeError("CUDA unavailable"), OSError("model missing"), ImportError("torch missing")):
            with self.subTest(error=type(error).__name__), patch("services.image_server.get_pipeline", side_effect=error):
                response = self.client.post(
                    "/v1/images/generations",
                    json={"model": MODEL_ID, "prompt": "frame", "size": "512x512"},
                )
                self.assertEqual(response.status_code, 503)
