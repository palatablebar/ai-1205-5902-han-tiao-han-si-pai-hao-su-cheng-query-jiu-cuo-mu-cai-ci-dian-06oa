"""Unit tests for M5 arc_spec_calibrator."""

from __future__ import annotations

import math
import unittest

from welding_rod_query.arc_spec_calibrator import ArcSpecCalibratorService, CalibrationDecision
from welding_rod_query.arc_spec_calibrator.contracts import CandidateFeatureVector


class TestArcSpecCalibrator(unittest.TestCase):
    """Independent tests for M5 arc_spec_calibrator without HTTP server."""

    def setUp(self) -> None:
        self.calibrator = ArcSpecCalibratorService()

    def test_extreme_positive_and_negative_logits_precision(self) -> None:
        """Logits at +/-500 compute stable Softmax & LogSumExp with Decimal error < 1e-6."""
        pos_report = self.calibrator.calibrate_raw_logits(
            codes=["E7018-1", "J507RH", "E5015"],
            logits=[500.0, 499.2, -500.0],
            temperature=1.0,
        )
        self.assertTrue(math.isfinite(pos_report.logsumexp_value))
        self.assertLess(pos_report.max_decimal_error, 1e-6)
        self.assertAlmostEqual(sum(c.probability for c in pos_report.candidates), 1.0, places=9)

        neg_report = self.calibrator.calibrate_raw_logits(
            codes=["E7018-1", "J507RH", "E5015"],
            logits=[-500.0, -500.5, -501.2],
            temperature=1.0,
        )
        self.assertTrue(math.isfinite(neg_report.logsumexp_value))
        self.assertLess(neg_report.max_decimal_error, 1e-6)
        self.assertAlmostEqual(sum(c.probability for c in neg_report.candidates), 1.0, places=9)

    def test_free_energy_rejects_ood_non_welding_query(self) -> None:
        """Non-welding OOD query triggers Helmholtz free energy rejection."""
        report = self.calibrator.calibrate_candidates(
            features=[CandidateFeatureVector("E7018", 0.0, 0.1, 0.1, 0.0)],
            domain_token_coverage=0.0,
            has_base_metal_match=False,
        )
        self.assertTrue(report.is_ood)
        self.assertEqual(report.decision, CalibrationDecision.REJECT_OOD)
        self.assertGreater(report.free_energy, report.energy_threshold)

    def test_high_free_energy_logits_marked_ood(self) -> None:
        """Flat weak logits exceed energy threshold and reject as OOD."""
        report = self.calibrator.calibrate_raw_logits(
            codes=["E7018", "E5015", "ER50-6"],
            logits=[-0.5, -0.7, -0.9],
            temperature=1.25,
            domain_signal_present=True,
        )
        self.assertTrue(report.is_ood)
        self.assertEqual(report.decision, CalibrationDecision.REJECT_OOD)

    def test_in_domain_welding_candidates_accepted(self) -> None:
        """Strong in-domain welding features produce negative free energy and ACCEPT."""
        features = [
            CandidateFeatureVector("E7018-1", 0.0, 0.96, 0.95, 0.85),
            CandidateFeatureVector("E7018", 0.0, 0.85, 0.80, 0.20),
        ]
        report = self.calibrator.calibrate_candidates(
            features=features,
            domain_token_coverage=0.82,
            has_base_metal_match=True,
        )
        self.assertFalse(report.is_ood)
        self.assertEqual(report.decision, CalibrationDecision.ACCEPT)
        self.assertEqual(report.candidates[0].code, "E7018-1")
        self.assertLess(report.free_energy, report.energy_threshold)

    def test_invalid_temperature_or_non_finite_logit_raises(self) -> None:
        """Reject non-finite logits or non-positive temperature."""
        with self.assertRaises(ValueError):
            self.calibrator.calibrate_raw_logits(["E7018"], [math.nan])
        with self.assertRaises(ValueError):
            self.calibrator.calibrate_raw_logits(["E7018"], [1.0], temperature=0.0)

    def test_shift_invariance_of_softmax_probabilities(self) -> None:
        """Adding constant +500 to all logits preserves exact softmax probabilities."""
        base = self.calibrator.calibrate_raw_logits(["A", "B", "C"], [2.0, 1.0, -1.0], temperature=1.0)
        shifted = self.calibrator.calibrate_raw_logits(["A", "B", "C"], [502.0, 501.0, 499.0], temperature=1.0)
        for c1, c2 in zip(base.candidates, shifted.candidates):
            self.assertAlmostEqual(c1.probability, c2.probability, places=9)

    def test_low_confidence_review_state_for_uniform_in_domain_logits(self) -> None:
        """Near-uniform strong logits stay in-domain but flag LOW_CONFIDENCE_REVIEW."""
        report = self.calibrator.calibrate_raw_logits(
            codes=["A", "B", "C", "D"],
            logits=[4.0, 4.0, 4.0, 4.0],
            temperature=1.25,
            domain_signal_present=True,
        )
        self.assertFalse(report.is_ood)
        self.assertEqual(report.decision, CalibrationDecision.LOW_CONFIDENCE_REVIEW)


if __name__ == "__main__":
    unittest.main()
