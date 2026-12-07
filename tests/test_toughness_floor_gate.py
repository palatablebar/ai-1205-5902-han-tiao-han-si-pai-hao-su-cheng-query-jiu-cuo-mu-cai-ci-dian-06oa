"""Unit tests for M4 toughness_floor_gate."""

from __future__ import annotations

import unittest

from welding_rod_query.base_metal_norm import BaseMetalNormService
from welding_rod_query.core import ConfigHashMismatchError
from welding_rod_query.filler_alias_graph import FillerAliasGraphService
from welding_rod_query.toughness_floor_gate import ToughnessFloorGateService


class TestToughnessFloorGate(unittest.TestCase):
    """Independent tests for M4 toughness_floor_gate without HTTP server."""

    def setUp(self) -> None:
        self.metal_norm = BaseMetalNormService()
        self.graph = FillerAliasGraphService()
        self.gate = ToughnessFloorGateService()
        self.specs = {s.code: s for s in self.graph.list_specs()}

    def test_cryo_minus40_blocks_acidic_and_low_kv2_electrodes(self) -> None:
        """At -40C, E4303 and E71T-1C fail KV2 and hydrogen limits and receive block tickets."""
        metal = self.metal_norm.normalize("Q355NE")
        result = self.gate.evaluate(
            candidate_specs=[self.specs["E4303"], self.specs["E71T-1C"], self.specs["E7018-1"]],
            base_metal=metal,
            service_temp_c=-40,
        )
        passed_codes = [p.filler_code for p in result.passed]
        blocked_codes = {t.filler_code for t in result.blocked_tickets}
        self.assertEqual(passed_codes, ["E7018-1"])
        self.assertEqual(blocked_codes, {"E4303", "E71T-1C"})

    def test_block_ticket_contains_exact_shortfall_and_hydrogen_excess(self) -> None:
        """Block tickets quantify KV2 shortfall (J) and diffusible hydrogen excess (mL/100g)."""
        metal = self.metal_norm.normalize("Q460E")
        result = self.gate.evaluate(
            candidate_specs=[self.specs["E4303"]],
            base_metal=metal,
            service_temp_c=-40,
        )
        self.assertEqual(len(result.blocked_tickets), 1)
        ticket = result.blocked_tickets[0]
        self.assertGreater(ticket.kv2_shortfall_joules, 40.0)
        self.assertGreater(ticket.hydrogen_excess_ml, 15.0)
        self.assertIn("LOW_KV2_IMPACT_ENERGY", ticket.violation_codes)
        self.assertIn("EXCESS_DIFFUSIBLE_HYDROGEN", ticket.violation_codes)

    def test_yield_strength_undermatch_is_blocked(self) -> None:
        """Q460D (460 MPa yield) blocks undermatched E4303 (330 MPa yield)."""
        metal = self.metal_norm.normalize("Q460D")
        result = self.gate.evaluate(
            candidate_specs=[self.specs["E4303"], self.specs["E8018-G"]],
            base_metal=metal,
            service_temp_c=20,
        )
        e4303_ticket = next(t for t in result.blocked_tickets if t.filler_code == "E4303")
        self.assertIn("UNDERMATCHED_YIELD_STRENGTH", e4303_ticket.violation_codes)
        self.assertEqual([p.filler_code for p in result.passed], ["E8018-G"])

    def test_canary_rollout_tightens_kv2_and_hydrogen_floors(self) -> None:
        """Canary policy update tightens -40C KV2 & [H] limits immediately."""
        metal = self.metal_norm.normalize("Q355NE")
        before = self.gate.evaluate(
            candidate_specs=[self.specs["E7018"], self.specs["J507RH"]],
            base_metal=metal,
            service_temp_c=-40,
        )
        self.assertEqual({p.filler_code for p in before.passed}, {"E7018", "J507RH"})

        self.gate.invalidate_on_config_change(
            new_config_hash="arctic5902hash",
            version_tag="dict-v2026.12.05-arctic",
            policy_payload={
                "temperature_c_floors": {"-40": 54.0},
                "strict_kv2_margin_joules": 4.0,
                "strict_hydrogen_margin_ml": 0.5,
            },
        )
        after = self.gate.evaluate(
            candidate_specs=[self.specs["E7018"], self.specs["J507RH"]],
            base_metal=metal,
            service_temp_c=-40,
            expected_config_hash="arctic5902hash",
        )
        self.assertEqual([p.filler_code for p in after.passed], ["J507RH"])
        self.assertEqual([t.filler_code for t in after.blocked_tickets], ["E7018"])

    def test_stale_config_hash_raises_mismatch_error(self) -> None:
        """Supplying outdated config_hash raises ConfigHashMismatchError."""
        metal = self.metal_norm.normalize("Q355D")
        with self.assertRaises(ConfigHashMismatchError):
            self.gate.evaluate(
                candidate_specs=[self.specs["E7018"]],
                base_metal=metal,
                service_temp_c=-20,
                expected_config_hash="stale_hash_0000",
            )

    def test_room_temp_q355b_permits_e4303(self) -> None:
        """Non-cryogenic Q355B at +20C permits standard E4303 without block."""
        metal = self.metal_norm.normalize("Q355B")
        result = self.gate.evaluate(
            candidate_specs=[self.specs["E4303"]],
            base_metal=metal,
            service_temp_c=20,
        )
        self.assertEqual(len(result.blocked_tickets), 0)
        self.assertEqual([p.filler_code for p in result.passed], ["E4303"])

    def test_passed_candidates_ranked_by_safety_margin_ratio(self) -> None:
        """Passed candidates are sorted descending by combined safety margin ratio."""
        metal = self.metal_norm.normalize("S355J2")
        result = self.gate.evaluate(
            candidate_specs=[self.specs["E7018"], self.specs["E7018-1"], self.specs["J507RH"]],
            base_metal=metal,
            service_temp_c=-20,
        )
        ratios = [p.margin_ratio for p in result.passed]
        self.assertEqual(ratios, sorted(ratios, reverse=True))

    def test_dissimilar_joint_gate_takes_stricter_side(self) -> None:
        """Joint gate adopts stricter KV2 floor and tighter hydrogen ceiling from both sides."""
        joint = self.metal_norm.normalize_pair("Q355B", "Q460D", service_temp_c=-20)
        metal = joint.governing_base_metal()
        result = self.gate.evaluate(
            candidate_specs=[self.specs["E5015"], self.specs["E8018-G"]],
            base_metal=metal,
            service_temp_c=-20,
            dissimilar_joint=joint,
        )
        self.assertEqual(result.required_kv2_joules, 47.0)
        self.assertEqual(result.max_hydrogen_ml, 4.5)
        self.assertEqual([p.filler_code for p in result.passed], ["E8018-G"])
        blocked = {t.filler_code: t.violation_codes for t in result.blocked_tickets}
        self.assertIn("E5015", blocked)
        self.assertIn("UNDERMATCHED_YIELD_STRENGTH", blocked["E5015"])
        self.assertEqual(result.to_dict()["dissimilar_joint"]["joint_label"], "Q460D/Q355B")

    def test_dissimilar_joint_block_tickets_are_order_invariant(self) -> None:
        """Blocking outcome must not depend on which side was supplied first."""
        forward = self.metal_norm.normalize_pair("Q355B", "Q460D", service_temp_c=-20)
        reversed_order = self.metal_norm.normalize_pair("Q460D", "Q355B", service_temp_c=-20)
        first = self.gate.evaluate(
            [self.specs["E7018"], self.specs["E8018-G"]],
            forward.governing_base_metal(),
            -20,
            dissimilar_joint=forward,
        )
        second = self.gate.evaluate(
            [self.specs["E7018"], self.specs["E8018-G"]],
            reversed_order.governing_base_metal(),
            -20,
            dissimilar_joint=reversed_order,
        )
        self.assertEqual([p.filler_code for p in first.passed], [p.filler_code for p in second.passed])
        self.assertEqual(
            [t.filler_code for t in first.blocked_tickets],
            [t.filler_code for t in second.blocked_tickets],
        )


if __name__ == "__main__":
    unittest.main()
