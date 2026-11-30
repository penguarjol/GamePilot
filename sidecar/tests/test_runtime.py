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
        self.assertIn("start_parent_watchdog", names)
        self.assertIn("DEFAULT_STANDALONE_PORT", imported)
        self.assertIn("start_parent_watchdog", imported)
        self.assertIn("resource_dir", imported)
        self.assertIn("prepend_bundled_bin_to_path", imported)

    def test_parent_watchdog_exits_cleanly_with_broken_stderr_pipe(self):
        parent = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            stdin=subprocess.PIPE,
        )
        child = None
        try:
            child_code = (
                "import sys, time; "
                f"sys.path.insert(0, {str(SIDECAR_DIR)!r}); "
                "import runtime; "
                f"runtime.start_parent_watchdog({parent.pid}, interval_s=0.1); "
                "print('ready', flush=True); "
                "time.sleep(30)"
            )
            child = subprocess.Popen(
                [sys.executable, "-c", child_code],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            assert child.stdout is not None and child.stderr is not None
            self.assertEqual(child.stdout.readline().strip(), "ready")

            # Close stderr read end before parent exits to simulate Tauri closing pipes on exit.
            child.stderr.close()

            assert parent.stdin is not None
            parent.stdin.close()
            parent.wait(timeout=5)

            exit_code = child.wait(timeout=5)
            self.assertEqual(exit_code, 0)
        finally:
            if parent.stdin and not parent.stdin.closed:
                parent.stdin.close()
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=5)
            if child is not None:
                if child.stdout and not child.stdout.closed:
                    child.stdout.close()
                if child.stderr and not child.stderr.closed:
                    child.stderr.close()
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
