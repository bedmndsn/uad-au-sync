"""Tests for result reporting: counted summary plus a report file.

Bulk routine outcomes must never print as a wall of paths. Only
actionable errors list individually. No bundle is moved and no profile
is read.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from uad_au_sync.gui import cap_result_text, result_dialog_size  # noqa: E402
from uad_au_sync.sync import (  # noqa: E402
    ApplyResult,
    MoveAction,
    MoveResult,
    format_apply_report,
    format_apply_summary,
    write_apply_report,
)

DISABLED = Path("/Library/Application Support/Avid/Audio/Plug-Ins (Disabled UA)")


def conflict(i: int) -> MoveResult:
    dst = DISABLED / "Universal Audio" / f"UAD Demo {i}.aaxplugin"
    return MoveResult(
        status="conflict",
        src=Path("/enabled") / dst.name,
        dst=dst,
        quarantined=[
            DISABLED / ".uad-au-sync-conflicts" / "Universal Audio"
            / f"UAD Demo {i}.aaxplugin.conflict-1",
            DISABLED / ".uad-au-sync-conflicts" / "Universal Audio"
            / f"UAD Demo {i}.aaxplugin.conflict-2",
        ],
    )


def big_result() -> ApplyResult:
    return ApplyResult(
        moved=[
            MoveResult(status="moved", src=Path(f"/enabled/UAD M{i}.aaxplugin"),
                       dst=DISABLED / f"UAD M{i}.aaxplugin", quarantined=[])
            for i in range(51)
        ],
        conflicts=[conflict(i) for i in range(255)],
        skipped=[],
        errors=[],
    )


class SummaryTests(unittest.TestCase):
    def test_255_conflicts_cap_to_a_few_examples(self):
        summary = format_apply_summary(
            big_result(), unmatched=3,
            report_path=Path("/Users/x/Library/Logs/uad-au-sync/report.txt"),
        )
        self.assertIn("51 bundle(s) moved", summary)
        self.assertIn("255 duplicate bundle(s)", summary)
        self.assertIn("accounts for all 306 planned bundle move(s)", summary)
        self.assertIn("3 unmatched bundle(s) were left alone", summary)
        self.assertIn("252 more like them", summary)
        # Path renders with the platform separator (backslashes on
        # Windows), so build the expectation the same way.
        report = Path("/Users/x/Library/Logs/uad-au-sync/report.txt")
        self.assertIn(f"report at {report}", summary)
        # At most three example conflict paths, no quarantine wall.
        self.assertEqual(summary.count("UAD Demo"), 3)
        self.assertNotIn("quarantined duplicate:", summary)
        self.assertLess(len(summary.splitlines()), 5)

    def test_errors_list_individually(self):
        result = big_result()
        action = MoveAction(src_root=Path("/enabled"), dst_root=DISABLED,
                            rel_path=Path("Universal Audio/UAD Bad.aaxplugin"),
                            format="aax")
        result.errors.append((action, "PermissionError: denied"))
        summary = format_apply_summary(result, unmatched=3)
        self.assertIn("was 1 error", summary)
        self.assertIn("These errors need action:", summary)
        self.assertIn("UAD Bad.aaxplugin: PermissionError: denied", summary)

    def test_report_holds_full_detail(self):
        report = format_apply_report(big_result(), unmatched=3)
        self.assertEqual(report.count("quarantined duplicate:"), 510)
        self.assertIn("Unmatched, left alone: 3", report)
        self.assertIn("Moved: 51", report)

    def test_write_report_creates_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "logs" / "report.txt"
            written = write_apply_report(big_result(), unmatched=3,
                                         report_path=path)
            self.assertEqual(written, path)
            text = path.read_text(encoding="utf-8")
            self.assertIn("Conflicts quarantined: 255", text)

    def test_result_dialog_fits_small_display_at_255_conflicts(self):
        wall = "\n".join(f"quarantined duplicate: /very/long/path/{i}" for i in range(510))
        for screen in [(1280, 800), (1024, 640), (800, 600)]:
            width, height = result_dialog_size(wall, *screen)
            self.assertLessEqual(width, int(screen[0] * 0.85))
            self.assertLessEqual(height, int(screen[1] * 0.8))
            self.assertGreaterEqual(height, 180)

    def test_result_dialog_small_result_stays_small(self):
        width, height = result_dialog_size("Sync finished.", 1512, 982)
        self.assertLessEqual(height, 300)
        self.assertGreaterEqual(width, 420)

    def test_gui_cap_is_a_backstop(self):
        wall = "\n".join(f"line {i}" for i in range(800))
        capped = cap_result_text(wall)
        self.assertLessEqual(len(capped.splitlines()), 32)
        self.assertIn("more line(s) in the report file", capped)
        self.assertEqual(cap_result_text("short"), "short")


if __name__ == "__main__":
    unittest.main()
