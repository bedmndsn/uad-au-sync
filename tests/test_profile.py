"""Tests for UADSystemProfile.txt parsing and matching preview.

Synthetic data only -- never commit a real exported profile (its header
contains hardware identifiers).
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from uad_au_sync.sync import (  # noqa: E402
    compare_profile_to_blocklist,
    compute_profile_preview,
    normalize_key,
    parse_profile_text,
)

SYNTHETIC_PROFILE = """Universal Audio Inc.
System Profile
Generated: Jan 1, 2026 1:00:00 PM
UAD-2 Satellite: 1234567890
Software Version: 12.0.0.000
Plug-In Authorizations:
UAD Alpha Compressor: Authorized for all devices
UAD Beta Reverb Deluxe Edition: Demo not started
UAD Gamma EQ: Demo expired
UAD Delta Collection: Demo not started
"""


class ParseProfileTests(unittest.TestCase):
    def test_header_is_ignored(self):
        profile = parse_profile_text(SYNTHETIC_PROFILE)
        self.assertEqual(len(profile.entries), 4)
        self.assertEqual(len(profile.authorized), 1)
        self.assertEqual(len(profile.demo), 3)

    def test_keys_reuse_normalize_key(self):
        profile = parse_profile_text(SYNTHETIC_PROFILE)
        self.assertIn(normalize_key("UAD Alpha Compressor.component"), profile.authorized_keys)

    def test_empty_profile_raises(self):
        with self.assertRaises(ValueError):
            parse_profile_text("no authorizations here\n")


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.profile = parse_profile_text(SYNTHETIC_PROFILE)

    def test_exact_and_prefix_match(self):
        self.assertTrue(self.profile.match("alpha compressor").authorized)
        # Bundle name is short, profile name is long.
        self.assertFalse(self.profile.match("beta reverb").authorized)

    def test_collection_does_not_match_members(self):
        self.assertIsNone(self.profile.match("delta one"))


class PreviewTests(unittest.TestCase):
    def test_preview_is_dry_run_and_classifies(self):
        profile = parse_profile_text(SYNTHETIC_PROFILE)
        with tempfile.TemporaryDirectory() as tmp:
            enabled = Path(tmp) / "Components"
            disabled = Path(tmp) / "Components (Disabled UA)"
            for root, name in [
                (enabled, "UAD Alpha Compressor.component"),
                (enabled, "UAD Beta Reverb.component"),
                (enabled, "UAD Mystery Box.component"),
                (disabled, "UAD Gamma EQ.component"),
            ]:
                (root / name).mkdir(parents=True)
            preview = compute_profile_preview(
                profile=profile, formats={"au"}, scope="system",
                roots=[("au", enabled)],
            )
            self.assertEqual([b.name for b in preview.kept_authorized],
                             ["UAD Alpha Compressor.component"])
            self.assertEqual([a.bundle_name for a in preview.plan.to_disable],
                             ["UAD Beta Reverb.component"])
            self.assertEqual([b.name for b in preview.kept_unmatched],
                             ["UAD Mystery Box.component"])
            self.assertEqual([b.name for b in preview.staying_disabled],
                             ["UAD Gamma EQ.component"])
            # Nothing moved.
            self.assertTrue((enabled / "UAD Beta Reverb.component").exists())


class BlocklistCompareTests(unittest.TestCase):
    def test_compare_buckets(self):
        profile = parse_profile_text(SYNTHETIC_PROFILE)
        cmp = compare_profile_to_blocklist(profile, {"beta reverb", "stale entry"})
        self.assertEqual(len(cmp["demo_covered_by_blocklist"]), 1)
        self.assertEqual(len(cmp["demo_missing_from_blocklist"]), 2)
        self.assertEqual(cmp["blocklist_not_matching_demo"], ["stale entry"])


COLLECTION_PROFILE = """UAD UA 1176 Limiter Collection: Authorized for all devices
UAD Teletronix LA-2A Leveler Collection: Authorized for all devices
UAD Pultec Passive EQ Collection: Demo not started
UAD Pultec EQP-1A Legacy EQ: Authorized for all devices
UAD Ampeg SVT-3 Pro Bass Amplifier: Demo not started
UAD Ampeg SVT-VR Classic Bass Amplifier: Authorized for all devices
UAD Ampeg SVT-VR Bass Amplifier: Demo not started
UAD SSL 4000 G Bus Compressor Collection: Authorized for all devices
UAD SSL 4000 G Legacy Bus Compressor: Authorized for all devices
UAD Dangerous BAX EQ Collection: Demo not started
UAD ENGL 646 VS Guitar Amplifier: Demo not started
UAD Harrison 32C Channel EQ: Demo not started
"""


class CollectionMatchTests(unittest.TestCase):
    def setUp(self):
        self.profile = parse_profile_text(COLLECTION_PROFILE)

    def match(self, bundle):
        return self.profile.match(normalize_key(bundle))

    def test_collection_members_resolve(self):
        for bundle in ["UAD UA 1176 Rev A.component", "UAD UA 1176AE.component",
                       "UAD UA 1176LN Rev E.component",
                       "UAD Teletronix LA-2A Gray.component",
                       "UAD Teletronix LA-2.component"]:
            entry = self.match(bundle)
            self.assertIsNotNone(entry, bundle)
            self.assertTrue(entry.authorized, bundle)

    def test_pultec_legacy_hazard_stays_authorized(self):
        # Collection is demo; the Legacy EQ entry is authorized and must win
        # for its own bundles, while collection members resolve to demo.
        self.assertTrue(self.match("UAD Pultec EQP-1A Legacy.component").authorized)
        self.assertTrue(self.match("UAD Pultec EQP-1A.component").authorized)
        self.assertFalse(self.match("UAD Pultec MEQ-5.component").authorized)
        self.assertFalse(self.match("UAD Pultec HLF-3C.component").authorized)

    def test_squashed_and_classic_variants(self):
        self.assertFalse(self.match("UAD Ampeg SVT3Pro.component").authorized)
        self.assertTrue(self.match("UAD Ampeg SVTVR Classic.component").authorized)
        self.assertFalse(self.match("UAD Ampeg SVTVR.component").authorized)

    def test_ssl_series_number_and_legacy(self):
        self.assertTrue(self.match("UAD SSL G Bus Compressor.component").authorized)
        self.assertTrue(self.match("UAD SSL G Bus Compressor Legacy.component").authorized)

    def test_master_mix_and_model_prefix(self):
        self.assertFalse(self.match("UAD Dangerous BAX EQ Master.component").authorized)
        self.assertFalse(self.match("UAD Dangerous BAX EQ Mix.component").authorized)
        self.assertFalse(self.match("UAD ENGL E646 VS.component").authorized)

    def test_variant_suffix_resolves_to_base(self):
        self.assertFalse(self.match("UAD Harrison 32C SE.component").authorized)

    def test_unknown_stays_unmatched(self):
        self.assertIsNone(self.match("UAD CS-1.component"))
        self.assertIsNone(self.match("UAD Mystery Box.component"))

    def test_blocklist_alias_coverage(self):
        cmp = compare_profile_to_blocklist(
            self.profile, {normalize_key("UAD Pultec MEQ-5.component")})
        self.assertIn("UAD Pultec Passive EQ Collection",
                      cmp["demo_covered_by_blocklist"])


if __name__ == "__main__":
    unittest.main()
