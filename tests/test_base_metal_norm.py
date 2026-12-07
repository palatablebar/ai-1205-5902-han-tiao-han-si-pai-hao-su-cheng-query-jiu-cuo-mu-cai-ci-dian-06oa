"""Unit tests for M2 base_metal_norm (including  order-invariant equivalence)."""

from __future__ import annotations

import random
import unittest

from welding_rod_query.base_metal_norm import BaseMetalMetadata, BaseMetalNormService


class TestBaseMetalNorm(unittest.TestCase):
    """Independent tests for M2 base_metal_norm without HTTP server."""

    def test_shuffled_alias_pairs_produce_identical_classes(self) -> None:
        """Shuffling alias pairs and metadata preserves canonical representatives."""
        meta = [
            BaseMetalMetadata("Q355B", "GB/T 1591", 355, 20, is_legacy=False),
            BaseMetalMetadata("Q345B", "LEGACY_CN", 345, 20, is_legacy=True),
            BaseMetalMetadata("16Mn", "LEGACY_CN", 345, 20, is_legacy=True),
            BaseMetalMetadata("S355J2", "EN 10025", 355, -20, is_legacy=False),
            BaseMetalMetadata("Q460D", "GB/T 1591", 460, -20, is_legacy=False),
        ]
        pairs = [
            ("16Mn", "Q345B"),
            ("Q345B", "Q355B"),
            ("Q355B-Z15", "16Mn"),
            ("S355J2+N", "S355J2"),
            ("St52-3", "S355J2G3"),
            ("S355J2G3", "S355J2"),
            ("Q460ND", "Q460D"),
        ]

        baseline = BaseMetalNormService(alias_pairs=pairs, metadata_records=meta)
        rng = random.Random(20261205)
        for _ in range(8):
            shuffled_pairs = list(pairs)
            shuffled_meta = list(meta)
            rng.shuffle(shuffled_pairs)
            rng.shuffle(shuffled_meta)
            permuted = BaseMetalNormService(alias_pairs=shuffled_pairs, metadata_records=shuffled_meta)

            self.assertEqual(permuted.equivalence_fingerprint, baseline.equivalence_fingerprint)
            self.assertEqual(permuted.normalize("16Mn").canonical_grade, "Q355B")
            self.assertEqual(permuted.normalize("Q345B").canonical_grade, "Q355B")
            self.assertEqual(permuted.normalize("St52-3").canonical_grade, "S355J2")
            self.assertEqual(permuted.normalize("Q460ND").canonical_grade, "Q460D")

    def test_default_catalog_alias_resolution(self) -> None:
        """Default catalog resolves legacy Chinese and European steel aliases."""
        svc = BaseMetalNormService()
        q355 = svc.normalize("16Mn")
        self.assertTrue(q355.matched)
        self.assertEqual(q355.canonical_grade, "Q355B")
        self.assertIn("Q345B", q355.equivalence_members)

        s355 = svc.normalize("EN 10025 S355J2+N")
        self.assertTrue(s355.matched)
        self.assertEqual(s355.canonical_grade, "S355J2")
        self.assertEqual(s355.default_impact_temp_c, -20)

    def test_fullwidth_and_whitespace_cleaning(self) -> None:
        """Fullwidth characters and extra spaces in grade input are cleaned."""
        svc = BaseMetalNormService()
        res = svc.normalize("  Ｑ４６０ＮＤ ")
        self.assertTrue(res.matched)
        self.assertEqual(res.canonical_grade, "Q460D")
        self.assertEqual(res.yield_mpa, 460)

    def test_empty_input_returns_unmatched_unknown(self) -> None:
        """Blank base metal returns matched=False and UNKNOWN."""
        svc = BaseMetalNormService()
        res = svc.normalize("   ")
        self.assertFalse(res.matched)
        self.assertEqual(res.canonical_grade, "UNKNOWN")

    def test_uncataloged_grade_preserves_cleaned_code(self) -> None:
        """Unknown grade returns cleaned uppercase string with matched=False."""
        svc = BaseMetalNormService()
        res = svc.normalize("X70Pipeline")
        self.assertFalse(res.matched)
        self.assertEqual(res.canonical_grade, "X70PIPELINE")

    def test_list_classes_is_sorted_deterministically(self) -> None:
        """list_classes returns sorted canonical grades."""
        svc = BaseMetalNormService()
        grades = [c.canonical_grade for c in svc.list_classes()]
        self.assertEqual(grades, sorted(grades))
        self.assertGreaterEqual(len(grades), 7)

    def test_astm_gr50_normalization(self) -> None:
        """Normalize ASTM Gr50 alias to A572Gr50."""
        svc = BaseMetalNormService()
        res = svc.normalize("ASTM Gr50")
        self.assertTrue(res.matched)
        self.assertEqual(res.canonical_grade, "A572Gr50")

    def test_dissimilar_pair_normalizes_each_side_then_governs_high_strength(self) -> None:
        """Dissimilar joint normalizes both sides and equal-matches the high side."""
        svc = BaseMetalNormService()
        joint = svc.normalize_pair("Q460ND", "16Mn")
        self.assertEqual(joint.side_a.canonical_grade, "Q460D")
        self.assertEqual(joint.side_b.canonical_grade, "Q355B")
        self.assertEqual(joint.governing_yield_mpa, 460)
        self.assertEqual(joint.governing_side.canonical_grade, "Q460D")
        self.assertEqual(joint.strength_mismatch_mpa, 105)
        self.assertTrue(joint.cold_crack_risk)
        self.assertTrue(joint.require_low_hydrogen)
        self.assertEqual(joint.governing_base_metal().yield_mpa, 460)

    def test_dissimilar_pair_is_order_invariant(self) -> None:
        """Swapping the two raw sides yields byte-identical joint normalization."""
        svc = BaseMetalNormService()
        forward = svc.normalize_pair("Q355B", "Q460D", service_temp_c=-20)
        reversed_order = svc.normalize_pair("Q460D", "Q355B", service_temp_c=-20)
        self.assertEqual(forward.joint_label, reversed_order.joint_label)
        self.assertEqual(forward.to_dict(), reversed_order.to_dict())

    def test_dissimilar_pair_low_temperature_requires_low_hydrogen(self) -> None:
        """Cold service temperature enables the joint-level low-hydrogen rule."""
        svc = BaseMetalNormService()
        room = svc.normalize_pair("Q355B", "Q355D", service_temp_c=20)
        cold = svc.normalize_pair("Q355B", "Q355D", service_temp_c=-40)
        self.assertFalse(room.cold_crack_risk)
        self.assertTrue(cold.require_low_hydrogen)


if __name__ == "__main__":
    unittest.main()
