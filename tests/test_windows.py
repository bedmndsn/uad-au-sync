"""Windows support tests. No Windows machine required.

Windows paths and formats are injected, and bundle listing/matching
runs against fake folder trees, so this passes on Linux and macOS CI
as well as on the Windows runner. Windows support is experimental and
untested on real Windows hardware; these tests cover the logic that
can be covered without hardware.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from uad_au_sync import cli, gui  # noqa: E402
from uad_au_sync.sync import (  # noqa: E402
    available_formats,
    compute_profile_preview,
    default_report_path,
    disabled_dir_for,
    list_bundles,
    normalize_key,
    parse_profile_text,
    plugin_dirs,
    plugin_roots,
)

WIN_ENV = {
    "ProgramFiles": r"C:\Program Files",
    "LOCALAPPDATA": r"C:\Users\example\AppData\Local",
}

PROFILE = """Universal Audio Inc.
System Profile
Plug-In Authorizations:
UAD Alpha Compressor: Authorized for all devices
UAD Beta Reverb: Demo not started
UAD Gamma EQ Collection: Demo not started
"""


class WindowsPathTests(unittest.TestCase):
    def test_system_dirs_match_ua_documented_locations(self):
        dirs = plugin_dirs("win32", "system", WIN_ENV)
        self.assertEqual(
            str(dirs["vst3"]), r"C:\Program Files\Common Files\VST3"
        )
        self.assertEqual(
            str(dirs["vst"]),
            r"C:\Program Files\Steinberg\VstPlugins\Universal Audio",
        )
        self.assertEqual(
            str(dirs["aax"]),
            r"C:\Program Files\Common Files\Avid\Audio\Plug-Ins",
        )
        self.assertNotIn("au", dirs)

    def test_user_dir_is_localappdata_vst3(self):
        dirs = plugin_dirs("win32", "user", WIN_ENV)
        self.assertEqual(
            str(dirs["vst3"]),
            r"C:\Users\example\AppData\Local\Programs\Common\VST3",
        )

    def test_program_files_env_override(self):
        dirs = plugin_dirs("win32", "system", {"ProgramFiles": r"D:\Apps"})
        self.assertTrue(str(dirs["vst3"]).startswith(r"D:\Apps"))

    def test_no_au_on_windows(self):
        self.assertEqual(available_formats("win32"), ("vst", "vst3", "aax"))
        self.assertEqual(
            cli.parse_formats("all", platform="win32"), {"vst", "vst3", "aax"}
        )
        with self.assertRaises(SystemExit):
            cli.parse_formats("au", platform="win32")
        self.assertEqual(cli.default_formats("win32"), "all")
        self.assertEqual(cli.default_formats("darwin"), "au")

    def test_roots_skip_au_on_windows(self):
        roots = plugin_roots({"au", "vst3"}, "system", "win32", WIN_ENV)
        self.assertEqual([fmt for fmt, _ in roots], ["vst3"])

    def test_disabled_sibling(self):
        dirs = plugin_dirs("win32", "system", WIN_ENV)
        self.assertEqual(
            str(disabled_dir_for(dirs["vst3"])),
            r"C:\Program Files\Common Files\VST3 (Disabled UA)",
        )

    def test_report_path_windows(self):
        from datetime import datetime

        path = default_report_path(
            now=datetime(2026, 12, 20, 12, 0, 0),
            platform="win32",
            environ=WIN_ENV,
            home=Path("/home/example"),
        )
        self.assertIn("uad-au-sync", str(path))
        self.assertTrue(str(path).endswith("uad-au-sync-report-20261220-120000.txt"))


class WindowsBundleListingTests(unittest.TestCase):
    def test_dll_files_and_vst3_folders_and_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # VST2: plain .dll files, mono variant included.
            (root / "UAD Alpha Compressor.dll").write_text("x")
            (root / "UAD Beta Reverb (m).dll").write_text("x")
            (root / "Other Vendor.dll").write_text("x")
            vst = list_bundles(root, fmt="vst")
            self.assertEqual(
                [b.name for b in vst],
                ["UAD Alpha Compressor.dll", "UAD Beta Reverb (m).dll"],
            )
            # VST3: DSP in Universal Audio subfolder (folder bundle),
            # native UADx as a single file at the root.
            dsp = root / "Universal Audio" / "UAD Alpha Compressor.vst3"
            dsp.mkdir(parents=True)
            (dsp / "Contents").mkdir()
            (root / "UADx Beta Reverb.vst3").write_text("x")
            (root / "Someone Else.vst3").mkdir()
            vst3 = list_bundles(root, fmt="vst3")
            self.assertEqual(
                sorted(str(b.rel_path) for b in vst3),
                [
                    "UADx Beta Reverb.vst3",
                    str(Path("Universal Audio/UAD Alpha Compressor.vst3")),
                ],
            )

    def test_aaxplugin_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "UAD Alpha Compressor.aaxplugin").mkdir()
            (root / "UAD Beta Reverb.aaxplugin").mkdir()
            aax = list_bundles(root, fmt="aax")
            self.assertEqual(len(aax), 2)

    def test_normalize_windows_names(self):
        self.assertEqual(
            normalize_key("UAD Alpha Compressor.dll"), "alpha compressor"
        )
        self.assertEqual(
            normalize_key("UAD Beta Reverb (64-bit).dll"), "beta reverb"
        )
        self.assertEqual(
            normalize_key("UADx Gamma EQ x64.vst3"), "gamma eq"
        )
        self.assertEqual(
            normalize_key("UAD Beta Reverb (m).dll"), "beta reverb"
        )


class WindowsPreviewTests(unittest.TestCase):
    def test_preview_over_fake_windows_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vst3 = root / "VST3"
            (vst3 / "Universal Audio").mkdir(parents=True)
            (vst3 / "Universal Audio" / "UAD Alpha Compressor.vst3").mkdir()
            (vst3 / "Universal Audio" / "UAD Beta Reverb.vst3").mkdir()
            (vst3 / "UADx Gamma EQ.vst3").write_text("x")
            (vst3 / "UAD Mystery Box.vst3").mkdir()
            profile = parse_profile_text(PROFILE)
            preview = compute_profile_preview(
                profile=profile,
                formats={"vst3"},
                scope="system",
                roots=[("vst3", vst3)],
            )
            self.assertEqual(
                [b.name for b in preview.kept_authorized],
                ["UAD Alpha Compressor.vst3"],
            )
            self.assertEqual(
                sorted(a.bundle_name for a in preview.plan.to_disable),
                ["UAD Beta Reverb.vst3", "UADx Gamma EQ.vst3"],
            )
            self.assertEqual(
                [b.name for b in preview.kept_unmatched],
                ["UAD Mystery Box.vst3"],
            )


class WindowsGuiHelperTests(unittest.TestCase):
    def test_elevated_command_redirects_output(self):
        exe, params = gui.windows_elevated_cli_command(
            ["profile-sync", r"C:\Users\example\Desktop\UADSystemProfile.txt", "--yes"],
            Path(r"C:\Users\example\AppData\Local\Temp\out.log"),
        )
        self.assertEqual(exe, "cmd.exe")
        self.assertIn("profile-sync", params)
        self.assertIn("out.log", params)
        self.assertIn("2>&1", params)

    def test_drop_data_windows_path_with_spaces(self):
        self.assertEqual(
            gui.parse_drop_data(r"C:\Users\example\My Exports\UADSystemProfile.txt"),
            Path(r"C:\Users\example\My Exports\UADSystemProfile.txt"),
        )

    def test_experimental_note_present(self):
        self.assertIn("experimental", gui.WINDOWS_EXPERIMENTAL_NOTE)
        self.assertIn("not been tested", gui.WINDOWS_EXPERIMENTAL_NOTE)


if __name__ == "__main__":
    unittest.main()
