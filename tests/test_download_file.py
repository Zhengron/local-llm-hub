from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from lib.download_file import download, main, sha256


class FakeResponse:
    def __init__(
        self, payload: bytes, status_code: int = 200, *, include_length: bool = True
    ) -> None:
        self.payload = payload
        self.status_code = status_code
        self.headers = {"Content-Length": str(len(payload))} if include_length else {}

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    def iter_content(self, chunk_size: int) -> list[bytes]:
        return [self.payload[:chunk_size], b"", self.payload[chunk_size:]]


class DownloadFileTests(unittest.TestCase):
    def test_retries_must_be_positive(self) -> None:
        with self.assertRaisesRegex(ValueError, "at least 1"):
            download("https://example.invalid/model", Path("unused"), "0" * 64, retries=0)

    def test_sha256_and_fresh_download(self) -> None:
        payload = b"complete-model"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            destination = Path(directory) / "model.bin"
            with mock.patch("lib.download_file.requests.get", return_value=FakeResponse(payload)):
                download("https://example.invalid/model", destination, digest, retries=1)
            self.assertEqual(destination.read_bytes(), payload)
            self.assertEqual(sha256(destination), digest)
            self.assertFalse(destination.with_name("model.bin.part").exists())

    def test_resume_uses_range_and_appends(self) -> None:
        payload = b"first-second"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            destination = Path(directory) / "model.bin"
            destination.with_name("model.bin.part").write_bytes(b"first-")
            fake_get = mock.Mock(return_value=FakeResponse(b"second", status_code=206))
            with mock.patch("lib.download_file.requests.get", fake_get):
                download("https://example.invalid/model", destination, digest, retries=1)
            self.assertEqual(destination.read_bytes(), payload)
            self.assertEqual(fake_get.call_args.kwargs["headers"], {"Range": "bytes=6-"})

    def test_range_ignored_restarts_partial_file(self) -> None:
        payload = b"replacement"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            destination = Path(directory) / "model.bin"
            destination.with_name("model.bin.part").write_bytes(b"stale")
            with mock.patch("lib.download_file.requests.get", return_value=FakeResponse(payload)):
                download("https://example.invalid/model", destination, digest, retries=1)
            self.assertEqual(destination.read_bytes(), payload)

    def test_network_error_retries_then_succeeds(self) -> None:
        payload = b"ok"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            destination = Path(directory) / "model.bin"
            responses = [requests.ConnectionError("offline"), FakeResponse(payload)]
            with (
                mock.patch("lib.download_file.requests.get", side_effect=responses),
                mock.patch("lib.download_file.time.sleep") as sleep,
            ):
                download("https://example.invalid/model", destination, digest, retries=2)
            sleep.assert_called_once_with(1)
            self.assertEqual(destination.read_bytes(), payload)

    def test_final_network_error_retains_partial(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            destination = Path(directory) / "model.bin"
            with mock.patch(
                "lib.download_file.requests.get", side_effect=requests.ConnectionError("offline")
            ):
                with self.assertRaisesRegex(RuntimeError, "partial retained"):
                    download("https://example.invalid/model", destination, "0" * 64, retries=1)

    def test_hash_mismatch_does_not_publish_file(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            destination = Path(directory) / "model.bin"
            with mock.patch("lib.download_file.requests.get", return_value=FakeResponse(b"wrong")):
                with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                    download("https://example.invalid/model", destination, "0" * 64, retries=1)
            self.assertFalse(destination.exists())
            self.assertTrue(destination.with_name("model.bin.part").exists())

    def test_unknown_length_and_suppressed_progress(self) -> None:
        payload = b"unknown-size"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            destination = Path(directory) / "model.bin"
            with (
                mock.patch(
                    "lib.download_file.requests.get",
                    return_value=FakeResponse(payload, include_length=False),
                ),
                mock.patch("lib.download_file.time.monotonic", side_effect=[100.0, 99.0]),
            ):
                download("https://example.invalid/model", destination, digest, retries=1)
            self.assertEqual(destination.read_bytes(), payload)

    def test_main_parses_cli_arguments(self) -> None:
        with (
            mock.patch(
                "sys.argv",
                [
                    "download_file.py",
                    "--url",
                    "https://example.invalid/model",
                    "--destination",
                    "model.bin",
                    "--sha256",
                    "a" * 64,
                    "--retries",
                    "3",
                ],
            ),
            mock.patch("lib.download_file.download") as download_mock,
        ):
            self.assertEqual(main(), 0)
        args = download_mock.call_args.args
        self.assertEqual(args[0], "https://example.invalid/model")
        self.assertEqual(args[2:], ("a" * 64, 3))
        self.assertTrue(args[1].is_absolute())


if __name__ == "__main__":
    unittest.main()
