from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services.comfyui_runtime import CurrentProcess, main, run_comfy


class ComfyUiRuntimeTests(unittest.TestCase):
    def test_current_process_invokes_exit_function(self) -> None:
        exit_function = mock.Mock()
        self.assertTrue(CurrentProcess(exit_function).request_stop())
        exit_function.assert_called_once_with(0)

    def test_run_records_real_pid_passes_arguments_and_cleans_pid(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            root = Path(directory)
            main_path = root / "fake_main.py"
            pid_path = root / "data" / "runtime.pid"
            output_path = root / "observed.txt"
            main_path.write_text(
                "from pathlib import Path\n"
                "import os, sys\n"
                f"Path({str(output_path)!r}).write_text(str(os.getpid()) + '|' + '|'.join(sys.argv[1:]), encoding='utf-8')\n",
                encoding="utf-8",
            )
            previous_argv = sys.argv.copy()
            previous_path = sys.path.copy()
            self.assertEqual(run_comfy(main_path, pid_path, ["--port", "8191"], root), 0)
            self.assertEqual(sys.argv, previous_argv)
            self.assertEqual(sys.path, previous_path)
            self.assertEqual(output_path.read_text(encoding="utf-8"), f"{os.getpid()}|--port|8191")
            self.assertFalse(pid_path.exists())

    def test_rejects_paths_outside_project_root(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            root = Path(directory)
            inside = root / "main.py"
            inside.write_text("pass\n", encoding="utf-8")
            outside = root.parent / "outside.pid"
            with self.assertRaisesRegex(ValueError, "inside project root"):
                run_comfy(inside, outside, [], root)
            with self.assertRaisesRegex(ValueError, "inside project root"):
                run_comfy(outside, root / "runtime.pid", [], root)

    def test_missing_main_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            root = Path(directory)
            with self.assertRaisesRegex(FileNotFoundError, "main file is missing"):
                run_comfy(root / "missing.py", root / "runtime.pid", [], root)

    def test_control_server_requires_loopback_and_token(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            root = Path(directory)
            main_path = root / "main.py"
            main_path.write_text("pass\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "loopback host"):
                run_comfy(
                    main_path,
                    root / "runtime.pid",
                    [],
                    root,
                    control_host="0.0.0.0",
                    control_port=0,
                    control_token="token",
                )
            with self.assertRaisesRegex(ValueError, "non-empty token"):
                run_comfy(
                    main_path,
                    root / "runtime.pid",
                    [],
                    root,
                    control_host="127.0.0.1",
                    control_port=0,
                )

    def test_control_server_starts_and_closes_on_normal_exit(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            root = Path(directory)
            main_path = root / "main.py"
            main_path.write_text("pass\n", encoding="utf-8")
            self.assertEqual(
                run_comfy(
                    main_path,
                    root / "runtime.pid",
                    [],
                    root,
                    control_host="127.0.0.1",
                    control_port=0,
                    control_token="token",
                ),
                0,
            )

    def test_pid_replaced_by_new_owner_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / "temp") as directory:
            root = Path(directory)
            pid_path = root / "runtime.pid"
            main_path = root / "replace_pid.py"
            main_path.write_text(
                f"from pathlib import Path\nPath({str(pid_path)!r}).write_text('999999\\n', encoding='ascii')\n",
                encoding="utf-8",
            )
            run_comfy(main_path, pid_path, [], root)
            self.assertEqual(pid_path.read_text(encoding="ascii").strip(), "999999")

    def test_main_parses_wrapper_and_comfy_arguments(self) -> None:
        with (
            mock.patch(
                "sys.argv",
                [
                    "comfyui_runtime.py",
                    "--main",
                    "tools/ComfyUI-Qwen21/main.py",
                    "--runtime-pid-file",
                    "data/services/test.pid",
                    "--port",
                    "8191",
                ],
            ),
            mock.patch("services.comfyui_runtime.run_comfy", return_value=0) as runner,
        ):
            self.assertEqual(main(), 0)
        self.assertEqual(runner.call_args.args[2], ["--port", "8191"])


if __name__ == "__main__":
    unittest.main()
