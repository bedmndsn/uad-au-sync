"""Tests for idempotent bundle moves and partial-sync resume.

Regression coverage for the 2026-12-20 crash: a demo bundle already in
the disabled folder plus an enabled duplicate made shutil.move nest
into the existing destination and raise "Destination path ... already
exists", aborting the sync partway through.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from uad_au_sync.sync import (  # noqa: E402
    MoveAction,
    Plan,
    apply_plan,
    list_bundles,
    move_bundle,
)

REL = Path("Universal Audio/UAD 4K Channel Strip.aaxplugin")


def make_bundle(root: Path, rel: Path, marker: str) -> Path:
    bundle = root / rel
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents" / "marker.txt").write_text(marker)
    return bundle


class MoveBundleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.enabled = base / "Plug-Ins"
        self.disabled = base / "Plug-Ins (Disabled UA)"
        self.enabled.mkdir()
        self.disabled.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_plain_move(self):
        make_bundle(self.enabled, REL, "enabled")
        result = move_bundle(self.enabled, self.disabled, REL)
        self.assertEqual(result.status, "moved")
        self.assertFalse((self.enabled / REL).exists())
        self.assertEqual(
            (self.disabled / REL / "Contents" / "marker.txt").read_text(), "enabled"
        )

    def test_disable_when_destination_already_exists(self):
        # Exact crash shape: disabled copy present, enabled duplicate too.
        make_bundle(self.disabled, REL, "disabled-copy")
        make_bundle(self.enabled, REL, "enabled-copy")
        result = move_bundle(
            self.enabled, self.disabled, REL, conflict_root=self.disabled
        )
        self.assertEqual(result.status, "conflict")
        # Desired end state holds: nothing enabled remains.
        self.assertFalse((self.enabled / REL).exists())
        # Destination copy is canonical and untouched, with no nesting.
        self.assertEqual(
            (self.disabled / REL / "Contents" / "marker.txt").read_text(),
            "disabled-copy",
        )
        self.assertFalse((self.disabled / REL / REL.name).exists())
        # Duplicate preserved in quarantine, not deleted.
        self.assertEqual(len(result.quarantined), 1)
        quarantined = result.quarantined[0]
        self.assertIn(".uad-au-sync-conflicts", str(quarantined))
        self.assertEqual(
            (quarantined / "Contents" / "marker.txt").read_text(), "enabled-copy"
        )
        # Quarantined copy is invisible to bundle listing.
        names = [b.name for b in list_bundles(self.disabled, fmt="aax")]
        self.assertEqual(names, [REL.name])

    def test_enable_when_destination_already_exists(self):
        make_bundle(self.enabled, REL, "enabled-copy")
        make_bundle(self.disabled, REL, "disabled-copy")
        result = move_bundle(
            self.disabled, self.enabled, REL, conflict_root=self.disabled
        )
        self.assertEqual(result.status, "conflict")
        self.assertEqual(
            (self.enabled / REL / "Contents" / "marker.txt").read_text(),
            "enabled-copy",
        )
        self.assertFalse((self.enabled / REL / REL.name).exists())
        self.assertFalse((self.disabled / REL).exists())
        self.assertEqual(len(result.quarantined), 1)
        self.assertEqual(
            (result.quarantined[0] / "Contents" / "marker.txt").read_text(),
            "disabled-copy",
        )

    def test_previously_nested_duplicate_is_cleaned_out(self):
        # State left by an earlier buggy move: a same-named bundle
        # nested inside the destination bundle, plus an enabled copy.
        make_bundle(self.disabled, REL, "disabled-copy")
        make_bundle(self.disabled / REL, Path(REL.name), "nested-copy")
        make_bundle(self.enabled, REL, "enabled-copy")
        result = move_bundle(
            self.enabled, self.disabled, REL, conflict_root=self.disabled
        )
        self.assertEqual(result.status, "conflict")
        self.assertFalse((self.disabled / REL / REL.name).exists())
        self.assertFalse((self.enabled / REL).exists())
        markers = sorted(
            (q / "Contents" / "marker.txt").read_text() for q in result.quarantined
        )
        self.assertEqual(markers, ["enabled-copy", "nested-copy"])

    def test_missing_source_is_skipped(self):
        make_bundle(self.disabled, REL, "disabled-copy")
        result = move_bundle(self.enabled, self.disabled, REL)
        self.assertEqual(result.status, "skipped")
        self.assertTrue((self.disabled / REL).exists())

    def test_partial_sync_resume_is_idempotent(self):
        rel_a = Path("Universal Audio/UAD Alpha.aaxplugin")
        rel_b = Path("Universal Audio/UAD Beta.aaxplugin")
        # Simulate a crashed first run: Alpha already disabled, the
        # 4K bundle duplicated on both sides, Beta still enabled.
        make_bundle(self.disabled, rel_a, "alpha")
        make_bundle(self.disabled, REL, "disabled-copy")
        make_bundle(self.enabled, REL, "enabled-copy")
        make_bundle(self.enabled, rel_b, "beta")
        plan = Plan(
            to_enable=[],
            to_disable=[
                MoveAction(self.enabled, self.disabled, rel_a, "aax"),
                MoveAction(self.enabled, self.disabled, REL, "aax"),
                MoveAction(self.enabled, self.disabled, rel_b, "aax"),
            ],
        )
        result = apply_plan(plan=plan, clear_caches=False, restart_services=False)
        self.assertEqual(len(result.moved), 1)  # Beta
        self.assertEqual(len(result.conflicts), 1)  # 4K duplicate
        self.assertEqual(len(result.skipped), 1)  # Alpha already done
        self.assertEqual(result.errors, [])
        # Nothing demo remains enabled; no nesting anywhere.
        self.assertEqual(list_bundles(self.enabled, fmt="aax"), [])
        self.assertFalse((self.disabled / REL / REL.name).exists())
        # Re-running the same plan is a clean no-op.
        again = apply_plan(plan=plan, clear_caches=False, restart_services=False)
        self.assertEqual(len(again.moved), 0)
        self.assertEqual(len(again.conflicts), 0)
        self.assertEqual(len(again.skipped), 3)
        self.assertEqual(again.errors, [])

    def test_one_error_does_not_abort_the_rest(self):
        rel_bad = Path("Universal Audio/UAD Bad.aaxplugin")
        rel_good = Path("Universal Audio/UAD Good.aaxplugin")
        make_bundle(self.enabled, rel_bad, "bad")
        make_bundle(self.enabled, rel_good, "good")
        # A file where the destination parent directory must be created.
        (self.disabled / "Universal Audio").write_text("not a directory")
        plan = Plan(
            to_enable=[],
            to_disable=[
                MoveAction(self.enabled, self.disabled, rel_bad, "aax"),
                MoveAction(self.enabled, self.disabled, rel_good, "aax"),
            ],
        )
        # Both share the blocked parent, so use a separate good root pair
        # to prove later actions still run after an error.
        other_enabled = Path(self.tmp.name) / "Other"
        other_disabled = Path(self.tmp.name) / "Other (Disabled UA)"
        make_bundle(other_enabled, rel_good, "good")
        plan.to_disable[1] = MoveAction(
            other_enabled, other_disabled, rel_good, "aax"
        )
        result = apply_plan(plan=plan, clear_caches=False, restart_services=False)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(len(result.moved), 1)
        self.assertTrue((other_disabled / rel_good).exists())


if __name__ == "__main__":
    unittest.main()
