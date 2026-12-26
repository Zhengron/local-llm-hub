import sys
import tempfile
import types
import unittest
import json
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from services import qwen3_tts_server as server

ROOT = Path(__file__).resolve().parents[1]
TEST_TEMP_ROOT = Path(__file__).resolve().parents[1] / ".test-tmp"
TEST_TEMP_ROOT.mkdir(exist_ok=True)


class TtsServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(server.app)
        self.original_model = server._model
        self.original_base_model = server._base_model
        self.original_error = server._load_error

    def tearDown(self) -> None:
        server._model = self.original_model
        server._base_model = self.original_base_model
        server._load_error = self.original_error
        self.client.close()

    def test_health_reports_cuda_runtime_and_model_state(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["service"], "qwen3-tts")
        self.assertIn(payload["status"], {"ok", "degraded"})
        self.assertEqual(payload["cuda_available"], server.CUDA_AVAILABLE)
        self.assertIn("torch", payload)
        self.assertIn("unload_after_request", payload)
        self.assertEqual(self.client.get("/v1/models").status_code, 200)

    def test_webui_integration_is_optional_and_loopback_scoped(self) -> None:
        source = (ROOT / "services" / "qwen3_tts_server.py").read_text(encoding="utf-8")
        start = (ROOT / "Start-QwenTTS.ps1").read_text(encoding="utf-8")
        self.assertIn("QWEN_TTS_ENABLE_WEBUI", source)
        self.assertIn("mount_gradio_app", source)
        self.assertIn('path="/synthesis"', source)
        self.assertIn('path="/clone"', source)
        self.assertIn("generate_voice_clone", source)
        self.assertIn("QWEN_TTS_BASE_MODEL_PATH", source)
        self.assertIn("CUSTOM_VOICE_SPEAKER_CHOICES", source)
        self.assertIn("Uncle_Fu", source)
        self.assertIn("北京方言", source)
        self.assertIn("四川/成都方言", source)
        self.assertIn("Russian", source)
        self.assertIn("instruct", source)
        self.assertIn('server_name=args.ip', (ROOT / "tools" / "qwen3-tts-venv" / "Lib" / "site-packages" / "qwen_tts" / "cli" / "demo.py").read_text(encoding="utf-8"))
        self.assertIn("$env:QWEN_TTS_ENABLE_WEBUI", start)
        self.assertIn('"qwen3-tts.runtime.pid"', start)
        catalog = json.loads((ROOT / "SERVICE_CATALOG.json").read_text(encoding="utf-8"))
        tts = next(item for item in catalog["services"] if item["id"] == "qwen3-tts")
        self.assertEqual(tts["endpoint"]["webui_url"], "http://127.0.0.1:9880/synthesis/")
        self.assertIn("/clone/", tts["endpoint"]["webui_note"])
        self.assertEqual(tts["lifecycle"]["runtime_pid_file"], "data/services/qwen3-tts.runtime.pid")
        self.assertEqual(tts["lifecycle"]["control_token_file"], "data/services/qwen3-tts.control-token")
        self.assertEqual(tts["lifecycle"]["shutdown_url"], "http://127.0.0.1:9880/internal/shutdown")

    def test_base_clone_validates_reference_and_releases_model(self) -> None:
        model = Mock()
        model.generate_voice_clone.return_value = ([[0.0] * 240], 24000)
        fake_torch = Mock()
        fake_torch.inference_mode.return_value = nullcontext()
        fake_numpy = Mock(float32="float32")
        fake_numpy.asarray.return_value = [0.0] * 240
        fake_soundfile = Mock()
        fake_soundfile.write.side_effect = lambda buffer, *_args, **_kwargs: buffer.write(b"RIFF-clone-wav")
        with self.assertRaisesRegex(ValueError, "Reference audio"):
            server.clone_speech(None, "reference", False, "target", "Chinese")
        with self.assertRaisesRegex(ValueError, "Reference text"):
            server.clone_speech((24000, [0.0]), "", False, "target", "Chinese")
        with (
            patch.object(server, "get_base_model", return_value=model),
            patch.object(server, "release_model") as release,
            patch.object(server, "UNLOAD_AFTER_REQUEST", True),
            patch.object(server, "torch", fake_torch),
            patch.object(server, "np", fake_numpy),
            patch.object(server, "sf", fake_soundfile),
        ):
            output = server.clone_speech((24000, [0.0]), "reference", False, "target", "Chinese")
        self.assertTrue(output.startswith(b"RIFF"))
        model.generate_voice_clone.assert_called_once()
        kwargs = model.generate_voice_clone.call_args.kwargs
        self.assertEqual(kwargs["ref_text"], "reference")
        self.assertFalse(kwargs["x_vector_only_mode"])
        release.assert_called_once_with("base")

    def test_models_lists_custom_voice_and_base(self) -> None:
        ids = [item["id"] for item in server.models()["data"]]
        self.assertEqual(ids, ["Qwen3-TTS-12Hz-1.7B-CustomVoice", "Qwen3-TTS-12Hz-1.7B-Base"])

    def test_runtime_pid_is_restricted_to_data_directory(self) -> None:
        self.assertIsNone(server.write_runtime_pid(None))
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as directory:
            data_root = Path(directory).resolve()
            target = data_root / "tts.pid"
            self.assertEqual(server.write_runtime_pid(str(target), data_root), target)
            self.assertEqual(target.read_text(encoding="ascii"), str(server.os.getpid()))
            with self.assertRaisesRegex(RuntimeError, "must be inside"):
                server.write_runtime_pid(str(data_root.parent / "outside.pid"), data_root)

    def test_internal_shutdown_requires_control_token(self) -> None:
        with (
            patch.object(server, "CONTROL_TOKEN", "test-secret"),
            patch.object(server, "schedule_shutdown") as schedule,
        ):
            missing = self.client.post("/internal/shutdown")
            wrong = self.client.post(
                "/internal/shutdown", headers={"X-Local-Model-Control": "wrong"}
            )
            accepted = self.client.post(
                "/internal/shutdown", headers={"X-Local-Model-Control": "test-secret"}
            )
        self.assertEqual(missing.status_code, 403)
        self.assertEqual(wrong.status_code, 403)
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()["status"], "stopping")
        schedule.assert_called_once_with()

    def test_speech_returns_wav_and_releases_cuda_model(self) -> None:
        model = Mock()
        model.generate_custom_voice.return_value = ([[0.0] * 240], 24000)
        fake_torch = Mock()
        fake_torch.inference_mode.return_value = nullcontext()
        fake_numpy = Mock(float32="float32")
        fake_numpy.asarray.return_value = [0.0] * 240
        fake_soundfile = Mock()
        fake_soundfile.write.side_effect = lambda buffer, *_args, **_kwargs: buffer.write(b"RIFF-test-wav")
        with (
            patch.object(server, "get_model", return_value=model),
            patch.object(server, "release_model") as release,
            patch.object(server, "UNLOAD_AFTER_REQUEST", True),
            patch.object(server, "torch", fake_torch),
            patch.object(server, "np", fake_numpy),
            patch.object(server, "sf", fake_soundfile),
        ):
            response = self.client.post(
                "/v1/audio/speech",
                json={"input": "测试", "voice": "Vivian", "language": "Chinese", "instruct": "用成都方言"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertTrue(response.content.startswith(b"RIFF"))
        model.generate_custom_voice.assert_called_once()
        self.assertEqual(model.generate_custom_voice.call_args.kwargs["instruct"], "用成都方言")
        release.assert_called_once()

    def test_validation_and_inference_errors(self) -> None:
        unsupported = self.client.post(
            "/audio/speech", json={"input": "test", "response_format": "mp3"}
        )
        self.assertEqual(unsupported.status_code, 422)
        fake_torch = Mock()
        fake_torch.inference_mode.return_value = nullcontext()
        for error, expected in ((ValueError("bad voice"), 422), (RuntimeError("oom"), 503)):
            with (
                self.subTest(error=type(error).__name__),
                patch.object(server, "get_model", side_effect=error),
                patch.object(server, "release_model"),
                patch.object(server, "UNLOAD_AFTER_REQUEST", True),
                patch.object(server, "torch", fake_torch),
                patch.object(server, "np", Mock()),
                patch.object(server, "sf", Mock()),
            ):
                response = self.client.post("/audio/speech", json={"input": "test"})
                self.assertEqual(response.status_code, expected)
                self.assertIn(str(error), response.json()["detail"])

        with (
            patch.object(server, "torch", None),
            patch.object(server, "np", None),
            patch.object(server, "sf", None),
            patch.object(server, "UNLOAD_AFTER_REQUEST", False),
        ):
            response = self.client.post("/audio/speech", json={"input": "test"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("runtime dependencies", response.json()["detail"])

    def test_get_model_guards_runtime_and_loads_once(self) -> None:
        cached = object()
        server._model = cached
        self.assertIs(server.get_model(), cached)

        server._model = None
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as directory:
            model_path = Path(directory)
            fake_torch = Mock()
            with (
                patch.object(server, "MODEL_PATH", model_path),
                patch.object(server, "DEVICE", "cuda"),
                patch.object(server, "CUDA_AVAILABLE", False),
                patch.object(server, "torch", fake_torch),
                self.assertRaisesRegex(RuntimeError, "CUDA was requested"),
            ):
                server.get_model()

            loaded = object()

            class Loader:
                @staticmethod
                def from_pretrained(path, **kwargs):
                    self.assertEqual(path, str(model_path))
                    self.assertEqual(kwargs["device_map"], "cuda")
                    return loaded

            fake_package = types.SimpleNamespace(Qwen3TTSModel=Loader)
            server._model = None
            with (
                patch.object(server, "MODEL_PATH", model_path),
                patch.object(server, "DEVICE", "cuda"),
                patch.object(server, "CUDA_AVAILABLE", True),
                patch.object(server, "torch", fake_torch),
                patch.dict(sys.modules, {"qwen_tts": fake_package}),
            ):
                self.assertIs(server.get_model(), loaded)
                self.assertIs(server.get_model(), loaded)

            class CpuLoader:
                @staticmethod
                def from_pretrained(_path, **kwargs):
                    self.assertNotIn("device_map", kwargs)
                    return loaded

            server._model = None
            with (
                patch.object(server, "MODEL_PATH", model_path),
                patch.object(server, "DEVICE", "cpu"),
                patch.object(server, "torch", fake_torch),
                patch.dict(sys.modules, {"qwen_tts": types.SimpleNamespace(Qwen3TTSModel=CpuLoader)}),
            ):
                self.assertIs(server.get_model(), loaded)

    def test_get_base_model_guards_runtime_switches_and_loads_once(self) -> None:
        cached = object()
        server._base_model = cached
        self.assertIs(server.get_base_model(), cached)
        server._base_model = None
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as directory:
            model_path = Path(directory)
            fake_torch = Mock()
            with (
                patch.object(server, "BASE_MODEL_PATH", model_path),
                patch.object(server, "torch", None),
                self.assertRaisesRegex(RuntimeError, "runtime dependencies"),
            ):
                server.get_base_model()
            with (
                patch.object(server, "BASE_MODEL_PATH", TEST_TEMP_ROOT / "missing-base"),
                patch.object(server, "torch", fake_torch),
                self.assertRaisesRegex(RuntimeError, "base model directory not found"),
            ):
                server.get_base_model()
            with (
                patch.object(server, "BASE_MODEL_PATH", model_path),
                patch.object(server, "DEVICE", "cuda"),
                patch.object(server, "CUDA_AVAILABLE", False),
                patch.object(server, "torch", fake_torch),
                self.assertRaisesRegex(RuntimeError, "CUDA was requested"),
            ):
                server.get_base_model()

            loaded = object()

            class Loader:
                @staticmethod
                def from_pretrained(path, **kwargs):
                    self.assertEqual(path, str(model_path))
                    self.assertEqual(kwargs["device_map"], "cuda")
                    return loaded

            server._base_model = None
            with (
                patch.object(server, "BASE_MODEL_PATH", model_path),
                patch.object(server, "DEVICE", "cuda"),
                patch.object(server, "CUDA_AVAILABLE", True),
                patch.object(server, "torch", fake_torch),
                patch.dict(sys.modules, {"qwen_tts": types.SimpleNamespace(Qwen3TTSModel=Loader)}),
            ):
                self.assertIs(server.get_base_model(), loaded)
                self.assertIs(server.get_base_model(), loaded)

    def test_audio_input_normalization_supports_gradio_values(self) -> None:
        fake_numpy = Mock()
        fake_numpy.asarray.side_effect = lambda value: value
        fake_soundfile = Mock()
        fake_soundfile.read.return_value = ([0.1], 16000)
        with patch.object(server, "np", fake_numpy), patch.object(server, "sf", fake_soundfile):
            self.assertIsNone(server._audio_to_tuple(None))
            self.assertEqual(server._audio_to_tuple((16000, [0.1])), ([0.1], 16000))
            self.assertEqual(server._audio_to_tuple(([0.1], 16000)), ([0.1], 16000))
            self.assertEqual(server._audio_to_tuple({"path": "sample.wav"}), ([0.1], 16000))
            self.assertIsNone(server._audio_to_tuple(123))

    def test_missing_model_load_failure_and_release(self) -> None:
        server._model = None
        with (
            patch.object(server, "MODEL_PATH", TEST_TEMP_ROOT / "missing-tts-model"),
            self.assertRaisesRegex(RuntimeError, "model directory not found"),
        ):
            server.get_model()

        server._model = object()
        fake_torch = Mock()
        with (
            patch.object(server, "DEVICE", "cuda"),
            patch.object(server, "CUDA_AVAILABLE", True),
            patch.object(server, "torch", fake_torch),
        ):
            server.release_model()
        self.assertIsNone(server._model)
        fake_torch.cuda.empty_cache.assert_called_once()

    def test_dependency_and_loader_failures_and_locked_cache(self) -> None:
        with tempfile.TemporaryDirectory(dir=TEST_TEMP_ROOT) as directory:
            model_path = Path(directory)
            server._model = None
            with (
                patch.object(server, "MODEL_PATH", model_path),
                patch.object(server, "torch", None),
                self.assertRaisesRegex(RuntimeError, "runtime dependencies"),
            ):
                server.get_model()

            class FailingLoader:
                @staticmethod
                def from_pretrained(*_args, **_kwargs):
                    raise OSError("broken weights")

            server._model = None
            with (
                patch.object(server, "MODEL_PATH", model_path),
                patch.object(server, "DEVICE", "cpu"),
                patch.object(server, "torch", Mock()),
                patch.dict(sys.modules, {"qwen_tts": types.SimpleNamespace(Qwen3TTSModel=FailingLoader)}),
                self.assertRaisesRegex(OSError, "broken weights"),
            ):
                server.get_model()
            self.assertEqual(server._load_error, "broken weights")

            cached = object()

            class LockThatPopulates:
                def __enter__(self):
                    server._model = cached

                def __exit__(self, *_args):
                    return False

            server._model = None
            with patch.object(server, "_model_lock", LockThatPopulates()):
                self.assertIs(server.get_model(), cached)
