from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

import runtime


def _find_running_pid(image_name: str) -> int | None:
    if sys.platform != "win32":
        return None
    try:
        output = subprocess.check_output(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("INFO:"):
            continue
        parts = [part.strip('"') for part in line.split(",")]
        if len(parts) >= 2 and parts[0].lower() == image_name.lower():
            try:
                return int(parts[1])
            except ValueError:
                continue
    return None


class RuntimeTests(unittest.TestCase):
    def test_default_standalone_port(self):
        self.assertEqual(runtime.DEFAULT_STANDALONE_PORT, 8017)

    def test_is_pid_alive_current_process(self):
        self.assertTrue(runtime.is_pid_alive(os.getpid()))

    def test_is_pid_alive_invalid_pids(self):
        self.assertFalse(runtime.is_pid_alive(0))
        self.assertFalse(runtime.is_pid_alive(-1))

    def test_is_pid_alive_subprocess_lifecycle(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            stdin=subprocess.PIPE,
        )
        try:
            self.assertTrue(runtime.is_pid_alive(proc.pid))
            assert proc.stdin is not None
            proc.stdin.close()
            proc.wait(timeout=5)
            self.assertFalse(runtime.is_pid_alive(proc.pid))
        finally:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only process liveness check")
    def test_is_pid_alive_windows_gui_or_detached_create_no_window(self):
        for image_name in ("gamepilot-app.exe", "explorer.exe"):
            gui_pid = _find_running_pid(image_name)
            if gui_pid is not None:
                self.assertTrue(
                    runtime.is_pid_alive(gui_pid),
                    f"Expected {image_name} PID {gui_pid} to report alive",
                )

        proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            stdin=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        try:
            self.assertTrue(runtime.is_pid_alive(proc.pid))
            assert proc.stdin is not None
            proc.stdin.close()
            proc.wait(timeout=5)
            self.assertFalse(runtime.is_pid_alive(proc.pid))
        finally:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_resource_dir_unfrozen_and_frozen(self):
        anchor = SIDECAR_DIR / "api.py"
        with patch.object(sys, "frozen", False, create=True):
            self.assertEqual(runtime.resource_dir(anchor), anchor.resolve().parent)

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", tmp, create=True),
            ):
                self.assertEqual(runtime.resource_dir(anchor), Path(tmp))

    def test_prepend_bundled_bin_to_path(self):
        with (
            patch.object(sys, "frozen", False, create=True),
            patch.dict(os.environ, {"PATH": "existing_dir"}, clear=False),
        ):
            self.assertIsNone(runtime.prepend_bundled_bin_to_path())
            self.assertEqual(os.environ["PATH"], "existing_dir")

        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "clipper-sidecar.exe"
            expected_dir = fake_exe.resolve().parent
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(fake_exe)),
                patch.dict(os.environ, {"PATH": "existing_dir"}, clear=False),
            ):
                returned = runtime.prepend_bundled_bin_to_path()
                self.assertEqual(returned, expected_dir)
                self.assertEqual(
                    os.environ["PATH"],
                    f"{expected_dir}{os.pathsep}existing_dir",
                )
                runtime.prepend_bundled_bin_to_path()
                self.assertEqual(
                    os.environ["PATH"],
                    f"{expected_dir}{os.pathsep}existing_dir",
                )

    def test_api_parses_and_references_runtime_helpers(self):
        api_path = SIDECAR_DIR / "api.py"
        source = api_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(api_path))

        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "runtime"
            for alias in node.names
        }
        self.assertIn("DEFAULT_STANDALONE_PORT", names)
        self.assertIn("is_pid_alive", names)
        self.assertIn("DEFAULT_STANDALONE_PORT", imported)
        self.assertIn("is_pid_alive", imported)
        self.assertIn("resource_dir", imported)
        self.assertIn("prepend_bundled_bin_to_path", imported)


if __name__ == "__main__":
    unittest.main()
