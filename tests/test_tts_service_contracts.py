from __future__ import annotations

import importlib
import io
import os
import tempfile
import unittest
import wave
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

import numpy as np
from fastapi.testclient import TestClient


class _VoxModel:
    class _TtsModel:
        sample_rate = 16000

    tts_model = _TtsModel()

    def generate(self, **kwargs):
        self.kwargs = kwargs
        return np.zeros(320, dtype=np.float32)


class _CosyChunk:
    def cpu(self):
        return np.zeros((1, 320), dtype=np.float32)


class _CosyModel:
    sample_rate = 24000

    def inference_instruct2(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        yield {"tts_speech": _CosyChunk()}


class _FakeTorch:
    cuda = SimpleNamespace(is_available=lambda: False, manual_seed_all=lambda seed: None, empty_cache=lambda: None)

    @staticmethod
    def manual_seed(seed):
        return None

    @staticmethod
    def inference_mode():
        return nullcontext()

    @staticmethod
    def cat(chunks, dim=0):
        return SimpleNamespace(numpy=lambda: np.concatenate(chunks, axis=dim))


class _FakeSoundFile:
    @staticmethod
    def write(buffer, samples, sample_rate, format, subtype):
        pcm = np.clip(np.asarray(samples), -1.0, 1.0)
        pcm = (pcm * 32767).astype("<i2").tobytes()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes(pcm)


class TtsServiceContractTests(unittest.TestCase):
    def test_voxcpm_validation_success_and_shutdown_auth(self) -> None:
        module = importlib.import_module("services.voxcpm2_server")
        model = _VoxModel()
        with mock.patch.object(module, "torch", _FakeTorch), mock.patch.object(module, "np", np), mock.patch.object(module, "sf", _FakeSoundFile), mock.patch.object(module, "get_model", return_value=model), mock.patch.object(module, "_set_seed"), mock.patch.object(module, "_sample_rate", 16000):
            client = TestClient(module.app)
            self.assertEqual(client.post("/v1/audio/speech", json={"input": "", "model": "voxcpm2"}).status_code, 422)
            self.assertEqual(client.post("/v1/audio/speech", json={"input": "测试", "model": "other"}).status_code, 422)
            self.assertEqual(client.post("/v1/audio/speech", json={"input": "测试", "speed": 1.2}).status_code, 422)
            response = client.post("/v1/audio/speech", json={"input": "测试", "seed": 7})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["x-tts-seed"], "7")
            with wave.open(io.BytesIO(response.content), "rb") as wav:
                self.assertEqual(wav.getframerate(), 16000)
            self.assertIn("科技讲解者", model.kwargs["text"])
        self.assertEqual(TestClient(module.app).post("/internal/shutdown").status_code, 403)

    def test_cosyvoice_validation_success_and_stable_defaults(self) -> None:
        module = importlib.import_module("services.cosyvoice3_server")
        model = _CosyModel()
        seed = mock.Mock()
        with mock.patch.object(module, "torch", _FakeTorch), mock.patch.object(module, "np", np), mock.patch.object(module, "sf", _FakeSoundFile), mock.patch.object(module, "get_model", return_value=model), mock.patch.object(module, "_seed_function", seed):
            client = TestClient(module.app)
            self.assertEqual(client.post("/v1/audio/speech", json={"input": "测试", "speed": 2.1}).status_code, 422)
            response = client.post("/v1/audio/speech", json={"input": "长内容稳定性测试", "seed": 1986})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["x-tts-speed"], "1.08")
            seed.assert_called_once_with(1986)
            self.assertTrue(model.args[1].endswith("<|endofprompt|>"))
            with wave.open(io.BytesIO(response.content), "rb") as wav:
                self.assertEqual(wav.getframerate(), 24000)
        self.assertEqual(TestClient(module.app).post("/internal/shutdown").status_code, 403)

    def test_health_degrades_when_assets_are_missing(self) -> None:
        vox = importlib.import_module("services.voxcpm2_server")
        cosy = importlib.import_module("services.cosyvoice3_server")
        with tempfile.TemporaryDirectory() as temporary:
            missing = Path(temporary) / "missing"
            with mock.patch.object(vox, "MODEL_PATH", missing):
                self.assertEqual(vox.health()["status"], "degraded")
            with mock.patch.object(cosy, "MODEL_PATH", missing):
                self.assertEqual(cosy.health()["status"], "degraded")

    def test_voxcpm_runtime_pid_seed_cache_loader_and_release(self) -> None:
        module = importlib.import_module("services.voxcpm2_server")
        with tempfile.TemporaryDirectory() as temporary:
            pid_file = Path(temporary) / "runtime.pid"
            model_dir = Path(temporary) / "model"
            model_dir.mkdir()
            with mock.patch.object(module, "PID_FILE", str(pid_file)):
                module._write_runtime_pid()
            self.assertEqual(pid_file.read_text(encoding="ascii"), str(os.getpid()))
            fake_torch = SimpleNamespace(
                manual_seed=mock.Mock(),
                cuda=SimpleNamespace(is_available=lambda: True, manual_seed_all=mock.Mock(), empty_cache=mock.Mock()),
            )
            with mock.patch.object(module, "torch", fake_torch), mock.patch.object(module, "np", np):
                module._set_seed(11)
                fake_torch.manual_seed.assert_called_once_with(11)
                module._model = object()
                self.assertIs(module.get_model(), module._model)
                module.release_model()
                fake_torch.cuda.empty_cache.assert_called_once()
            module._model = None
            with mock.patch.object(module, "MODEL_PATH", Path(temporary) / "missing"):
                with self.assertRaisesRegex(RuntimeError, "model directory not found"):
                    module.get_model()
            fake_model = _VoxModel()
            voxcpm = ModuleType("voxcpm")
            voxcpm.VoxCPM = SimpleNamespace(from_pretrained=mock.Mock(return_value=fake_model))
            with mock.patch.object(module, "MODEL_PATH", model_dir), mock.patch.object(module, "torch", _FakeTorch), mock.patch.object(module, "np", np), mock.patch.object(module, "sf", _FakeSoundFile), mock.patch.object(module.importlib.util, "find_spec", return_value=object()), mock.patch.dict("sys.modules", {"voxcpm": voxcpm}):
                module._model = None
                self.assertIs(module.get_model(), fake_model)
                self.assertEqual(module._sample_rate, 16000)
                module._model = None
                voxcpm.VoxCPM.from_pretrained.side_effect = RuntimeError("load failed")
                with self.assertRaisesRegex(RuntimeError, "load failed"):
                    module.get_model()
                self.assertEqual(module._load_error, "load failed")
            module._model = None

    def test_voxcpm_timer_models_shutdown_and_failure_cleanup(self) -> None:
        module = importlib.import_module("services.voxcpm2_server")
        timer = mock.Mock()
        with mock.patch.object(module, "Timer", return_value=timer):
            module.schedule_shutdown()
        self.assertTrue(timer.daemon)
        timer.start.assert_called_once()
        self.assertEqual(module.models()["data"][0]["id"], "voxcpm2")
        with mock.patch.object(module, "CONTROL_TOKEN", "secret"), mock.patch.object(module, "schedule_shutdown") as stop:
            self.assertEqual(module.shutdown("secret")["status"], "stopping")
            stop.assert_called_once()
        with mock.patch.object(module, "torch", _FakeTorch), mock.patch.object(module, "np", np), mock.patch.object(module, "sf", _FakeSoundFile), mock.patch.object(module, "get_model", side_effect=RuntimeError("boom")), mock.patch.object(module, "KEEP_MODEL_LOADED", False), mock.patch.object(module, "release_model") as release:
            response = TestClient(module.app).post("/v1/audio/speech", json={"input": "失败测试"})
            self.assertEqual(response.status_code, 503)
            release.assert_called_once()
        client = TestClient(module.app)
        self.assertEqual(client.post("/v1/audio/speech", json={"input": "   "}).status_code, 422)
        self.assertEqual(client.post("/v1/audio/speech", json={"input": "测试", "response_format": "mp3"}).status_code, 422)

    def test_cosy_runtime_pid_cache_loader_release_and_errors(self) -> None:
        module = importlib.import_module("services.cosyvoice3_server")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            model_dir = root / "model"
            source_dir = root / "source"
            prompt = source_dir / "asset" / "prompt.wav"
            (source_dir / "cosyvoice").mkdir(parents=True)
            prompt.parent.mkdir(parents=True, exist_ok=True)
            model_dir.mkdir()
            prompt.write_bytes(b"wav")
            pid_file = root / "runtime.pid"
            with mock.patch.object(module, "PID_FILE", str(pid_file)):
                module._write_runtime_pid()
            self.assertEqual(pid_file.read_text(encoding="ascii"), str(os.getpid()))
            module._model = object()
            self.assertIs(module.get_model(), module._model)
            module._model = None
            with mock.patch.object(module, "MODEL_PATH", root / "missing"):
                with self.assertRaisesRegex(RuntimeError, "asset missing"):
                    module.get_model()
            cosyvoice = ModuleType("cosyvoice")
            cosyvoice_cli = ModuleType("cosyvoice.cli")
            cosyvoice_model = ModuleType("cosyvoice.cli.cosyvoice")
            cosyvoice_utils = ModuleType("cosyvoice.utils")
            cosyvoice_common = ModuleType("cosyvoice.utils.common")
            fake_model = _CosyModel()
            cosyvoice_model.AutoModel = mock.Mock(return_value=fake_model)
            seed_function = mock.Mock()
            cosyvoice_common.set_all_random_seed = seed_function
            fake_modules = {
                "cosyvoice": cosyvoice,
                "cosyvoice.cli": cosyvoice_cli,
                "cosyvoice.cli.cosyvoice": cosyvoice_model,
                "cosyvoice.utils": cosyvoice_utils,
                "cosyvoice.utils.common": cosyvoice_common,
            }
            with mock.patch.object(module, "MODEL_PATH", model_dir), mock.patch.object(module, "SOURCE_PATH", source_dir), mock.patch.object(module, "PROMPT_WAV", prompt), mock.patch.object(module, "torch", _FakeTorch), mock.patch.object(module.importlib.util, "find_spec", return_value=object()), mock.patch.dict("sys.modules", fake_modules):
                module._model = None
                self.assertIs(module.get_model(), fake_model)
                self.assertIs(module._seed_function, seed_function)
                module._model = None
                cosyvoice_model.AutoModel.side_effect = RuntimeError("load failed")
                with self.assertRaisesRegex(RuntimeError, "load failed"):
                    module.get_model()
                self.assertEqual(module._load_error, "load failed")
            fake_torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True, empty_cache=mock.Mock()))
            module._model = fake_model
            module._seed_function = seed_function
            with mock.patch.object(module, "torch", fake_torch):
                module.release_model()
            fake_torch.cuda.empty_cache.assert_called_once()

    def test_cosy_timer_models_shutdown_validation_and_cleanup(self) -> None:
        module = importlib.import_module("services.cosyvoice3_server")
        timer = mock.Mock()
        with mock.patch.object(module, "Timer", return_value=timer):
            module.schedule_shutdown()
        self.assertTrue(timer.daemon)
        timer.start.assert_called_once()
        self.assertEqual(module.models()["data"][0]["id"], "cosyvoice3")
        with mock.patch.object(module, "CONTROL_TOKEN", "secret"), mock.patch.object(module, "schedule_shutdown") as stop:
            self.assertEqual(module.shutdown("secret")["status"], "stopping")
            stop.assert_called_once()
        client = TestClient(module.app)
        self.assertEqual(client.post("/v1/audio/speech", json={"input": "   "}).status_code, 422)
        self.assertEqual(client.post("/v1/audio/speech", json={"input": "测试", "model": "other"}).status_code, 422)
        self.assertEqual(client.post("/v1/audio/speech", json={"input": "测试", "response_format": "mp3"}).status_code, 422)
        empty_model = SimpleNamespace(sample_rate=24000, inference_instruct2=lambda *args, **kwargs: iter(()))
        with mock.patch.object(module, "torch", _FakeTorch), mock.patch.object(module, "np", np), mock.patch.object(module, "sf", _FakeSoundFile), mock.patch.object(module, "get_model", return_value=empty_model), mock.patch.object(module, "_seed_function", mock.Mock()), mock.patch.object(module, "KEEP_MODEL_LOADED", False), mock.patch.object(module, "release_model") as release:
            response = client.post("/v1/audio/speech", json={"input": "无音频", "instruct": "fixed<|endofprompt|>"})
            self.assertEqual(response.status_code, 503)
            release.assert_called_once()


if __name__ == "__main__":
    unittest.main()
