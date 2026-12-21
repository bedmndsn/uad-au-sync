"""Tests for GUI helper logic. No window is opened and no profile is real."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from uad_au_sync import gui  # noqa: E402
from uad_au_sync.gui import (  # noqa: E402
    cli_command,
    cli_env,
    desktop_profile_path,
    find_desktop_profile,
    package_parent,
    parse_drop_data,
    preview_rows,
    run_cli,
)
from uad_au_sync.sync import compute_profile_preview, parse_profile_text  # noqa: E402

SYNTHETIC_PROFILE = """Universal Audio Inc.
System Profile
Plug-In Authorizations:
UAD Alpha Compressor: Authorized for all devices
UAD Beta Reverb: Demo not started
UAD CS-1: Demo not started
"""


class DesktopCheckTests(unittest.TestCase):
    def test_desktop_path(self):
        self.assertEqual(
            desktop_profile_path(Path("/Users/example")),
            Path("/Users/example/Desktop/UADSystemProfile.txt"),
        )

    def test_find_desktop_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertIsNone(find_desktop_profile(home))
            desktop = home / "Desktop"
            desktop.mkdir()
            profile = desktop / "UADSystemProfile.txt"
            profile.write_text(SYNTHETIC_PROFILE)
            self.assertEqual(find_desktop_profile(home), profile)


class DropDataTests(unittest.TestCase):
    def test_plain_path(self):
        self.assertEqual(
            parse_drop_data("/Users/example/Desktop/UADSystemProfile.txt"),
            Path("/Users/example/Desktop/UADSystemProfile.txt"),
        )

    def test_braced_path_with_spaces(self):
        self.assertEqual(
            parse_drop_data("{/Users/example/My Exports/UADSystemProfile.txt}"),
            Path("/Users/example/My Exports/UADSystemProfile.txt"),
        )

    def test_empty(self):
        self.assertIsNone(parse_drop_data("  "))


class PreviewRowsTests(unittest.TestCase):
    def test_rows_bucket_bundles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in (
                "UAD Alpha Compressor.component",
                "UAD Beta Reverb.component",
                "UAD CS-1.component",
            ):
                (root / name).mkdir()
            profile = parse_profile_text(
                SYNTHETIC_PROFILE.replace(
                    "UAD CS-1: Demo not started\n", ""
                )
            )
            preview = compute_profile_preview(
                profile=profile,
                formats={"au"},
                scope="user",
                roots=[("au", root)],
            )
            rows = preview_rows(preview)
            self.assertEqual(rows["kept"], ["[AU] UAD Alpha Compressor.component"])
            self.assertEqual(
                rows["would_disable"], ["[AU] UAD Beta Reverb.component"]
            )
            self.assertEqual(rows["would_reenable"], [])
            # No profile entry: left alone, exactly like an owned plug-in with no profile entry.
            self.assertIn("[AU] UAD CS-1.component", rows["unmatched"])


class CliCommandTests(unittest.TestCase):
    def test_cli_command_uses_current_interpreter(self):
        cmd = cli_command("profile-sync", "--yes")
        self.assertEqual(cmd[0], sys.executable)
        self.assertIn("profile-sync", cmd)

    def test_no_bare_console_script_invocation(self):
        # A stale installed `uad-au-sync` console script must never be
        # what the GUI runs; that shadowing caused the profile-sync
        # "invalid choice" failure on Dec 20, 2026.
        for args in (("profile-sync", "--yes"), ("restore",)):
            cmd = cli_command(*args)
            self.assertNotIn("uad-au-sync", cmd)
            self.assertEqual(cmd[1:3], ["-m", "uad_au_sync.cli"])

    def test_cli_env_pins_package_parent_first(self):
        env = cli_env({"PYTHONPATH": "/somewhere/else", "PATH": "/usr/bin"})
        parts = env["PYTHONPATH"].split(os.pathsep)
        self.assertEqual(parts[0], str(package_parent()))
        self.assertIn("/somewhere/else", parts)
        self.assertEqual(env["PATH"], "/usr/bin")
        # The pinned parent really is where this package lives.
        self.assertTrue((package_parent() / "uad_au_sync" / "cli.py").is_file())

    def test_run_cli_passes_pinned_env(self):
        captured = {}

        class FakeResult:
            returncode = 0
            stdout = ""
            stderr = ""

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return FakeResult()

        original = gui.subprocess.run
        original_is_root = gui.is_root
        original_is_windows = gui.IS_WINDOWS
        original_elevate = gui.windows_elevate_and_wait
        original_pythonpath = os.environ.get("PYTHONPATH")
        gui.subprocess.run = fake_run
        gui.is_root = lambda: False  # Even when tests run as root.
        try:
            run_cli(["profile-sync", "x.txt", "--yes"], scope="user")
            self.assertEqual(captured["cmd"][0], sys.executable)
            self.assertNotIn("uad-au-sync", captured["cmd"])
            pythonpath = captured["kwargs"]["env"]["PYTHONPATH"]
            self.assertTrue(pythonpath.startswith(str(package_parent())))

            # System scope on macOS goes through the administrator
            # dialog, and the PYTHONPATH pin rides inside the shell
            # command. Forced off-Windows so this assertion runs on
            # every platform, including the Windows CI runner.
            gui.IS_WINDOWS = False
            run_cli(["restore"], scope="both")
            self.assertEqual(captured["cmd"][:2], ["osascript", "-e"])
            script = captured["cmd"][2]
            self.assertIn("with administrator privileges", script)
            self.assertIn("PYTHONPATH=", script)
            # The AppleScript string escapes backslashes, which only
            # shows up when this runs on the Windows CI runner.
            self.assertIn(
                str(package_parent()), script.replace("\\\\", "\\")
            )
            self.assertIn("uad_au_sync.cli", script)

            # System scope on Windows elevates through UAC instead:
            # cmd.exe runs the same pinned CLI with output redirected
            # to a file, and the pin is exported for the elevated
            # process to inherit.
            elevated = {}

            def fake_elevate(executable, parameters):
                elevated["executable"] = executable
                elevated["parameters"] = parameters
                return 0

            gui.IS_WINDOWS = True
            gui.windows_elevate_and_wait = fake_elevate
            result = run_cli(["restore"], scope="both")
            self.assertEqual(result.returncode, 0)
            self.assertEqual(elevated["executable"], "cmd.exe")
            self.assertIn("uad_au_sync.cli", elevated["parameters"])
            self.assertTrue(
                os.environ["PYTHONPATH"].startswith(str(package_parent()))
            )
        finally:
            gui.subprocess.run = original
            gui.is_root = original_is_root
            gui.IS_WINDOWS = original_is_windows
            gui.windows_elevate_and_wait = original_elevate
            if original_pythonpath is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = original_pythonpath


if __name__ == "__main__":
    unittest.main()
