from __future__ import annotations

import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from services import whisper_server as server


TEST_TEMP_ROOT = Path(__file__).resolve().parents[1] / ".test-tmp"
TEST_TEMP_ROOT.mkdir(exist_ok=True)


class WhisperServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(server.app)
        self.original_model = server._model
        self.original_error = server._load_error

    def tearDown(self) -> None:
        server._model = self.original_model
        server._load_error = self.original_error
        self.client.close()

    def test_health_models_and_pid_boundary(self) -> None:
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["service"], "faster-whisper")
        self.assertEqual(self.client.get("/v1/models").status_code, 200)
        self.assertIsNone(server.write_runtime_pid(None))
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as directory:
            root = Path(directory).resolve()
            target = root / "whisper.pid"
            self.assertEqual(server.write_runtime_pid(str(target), root), target)
            with self.assertRaisesRegex(RuntimeError, "must be inside"):
                server.write_runtime_pid(str(root.parent / "outside.pid"), root)

    def test_shutdown_requires_control_token_and_schedules_exit(self) -> None:
        with (
            patch.object(server, "CONTROL_TOKEN", "test-secret"),
            patch.object(server, "schedule_shutdown") as schedule,
        ):
            self.assertEqual(self.client.post("/internal/shutdown").status_code, 403)
            self.assertEqual(
                self.client.post(
                    "/internal/shutdown",
                    headers={"X-Local-Model-Control": "wrong"},
                ).status_code,
                403,
            )
            response = self.client.post(
                "/internal/shutdown",
                headers={"X-Local-Model-Control": "test-secret"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["service"], "faster-whisper")
        schedule.assert_called_once_with()

    def test_schedule_shutdown_uses_daemon_timer(self) -> None:
        timer = Mock()
        with patch.object(server, "Timer", return_value=timer) as timer_factory:
            server.schedule_shutdown()
        timer_factory.assert_called_once_with(0.2, server.os._exit, args=(0,))
        self.assertTrue(timer.daemon)
        timer.start.assert_called_once_with()

    def test_transcription_returns_word_timestamps_and_cleans_upload(self) -> None:
        word = types.SimpleNamespace(word="你好", start=0.1, end=0.6, probability=0.9)
        segment = types.SimpleNamespace(text="你好", words=[word])
        info = types.SimpleNamespace(language="zh", duration=0.7)
        model = Mock()
        model.transcribe.return_value = (iter([segment]), info)
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as directory:
            with (
                patch.object(server, "TEMP_ROOT", Path(directory)),
                patch.object(server, "get_model", return_value=model),
                patch.object(server, "release_model") as release,
                patch.object(server, "UNLOAD_AFTER_REQUEST", True),
            ):
                response = self.client.post(
                    "/v1/audio/transcriptions",
                    data={"model": server.MODEL_ID, "language": "zh", "response_format": "verbose_json", "timestamp_granularities[]": "word"},
                    files={"file": ("voice.wav", b"RIFFxxxxWAVE", "audio/wav")},
                )
                self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["words"][0]["word"], "你好")
        model.transcribe.assert_called_once()
        release.assert_called_once()

    def test_validation_and_inference_failures(self) -> None:
        base = {"model": server.MODEL_ID, "response_format": "verbose_json", "timestamp_granularities[]": "word"}
        cases = [
            ({**base, "model": "missing"}, ("voice.wav", b"RIFF", "audio/wav")),
            ({**base, "response_format": "json"}, ("voice.wav", b"RIFF", "audio/wav")),
            (base, ("voice.exe", b"data", "application/octet-stream")),
            (base, ("voice.wav", b"", "audio/wav")),
        ]
        for data, upload in cases:
            with self.subTest(data=data, upload=upload[0]):
                response = self.client.post("/v1/audio/transcriptions", data=data, files={"file": upload})
                self.assertEqual(response.status_code, 422)
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as directory:
            with (
                patch.object(server, "TEMP_ROOT", Path(directory)),
                patch.object(server, "get_model", side_effect=RuntimeError("oom")),
                patch.object(server, "release_model"),
            ):
                response = self.client.post(
                    "/v1/audio/transcriptions", data=base,
                    files={"file": ("voice.wav", b"RIFFxxxxWAVE", "audio/wav")},
                )
        self.assertEqual(response.status_code, 503)
        self.assertIn("oom", response.json()["detail"])

    def test_get_model_cache_guards_and_release(self) -> None:
        cached = object()
        server._model = cached
        self.assertIs(server.get_model(), cached)
        server._model = None
        with patch.object(server, "MODEL_PATH", TEST_TEMP_ROOT / "missing-whisper"), self.assertRaisesRegex(RuntimeError, "model directory"):
            server.get_model()
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as directory:
            with (
                patch.object(server, "MODEL_PATH", Path(directory)),
                patch.object(server.importlib.util, "find_spec", return_value=None),
                self.assertRaisesRegex(RuntimeError, "dependency"),
            ):
                server.get_model()
        server._model = object()
        server.release_model()
        self.assertIsNone(server._model)


if __name__ == "__main__":
    unittest.main()
