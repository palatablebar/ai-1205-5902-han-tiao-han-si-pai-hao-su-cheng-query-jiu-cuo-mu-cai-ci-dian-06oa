"""Unit tests for M3 filler_alias_graph."""

from __future__ import annotations

import unittest

from welding_rod_query.base_metal_norm import BaseMetalNormService
from welding_rod_query.core import ConfigHashMismatchError
from welding_rod_query.electrode_code_lexer import ElectrodeLexerService
from welding_rod_query.filler_alias_graph import FillerAliasGraphService


class TestFillerAliasGraph(unittest.TestCase):
    """Independent tests for M3 filler_alias_graph without HTTP server."""

    def setUp(self) -> None:
        self.lexer = ElectrodeLexerService()
        self.metal_norm = BaseMetalNormService()
        self.graph = FillerAliasGraphService()

    def test_tarjan_scc_breaks_mutual_reference_cycles(self) -> None:
        """Tarjan SCC collapses J507<->结507<->E5015 mutual cycle into DAG."""
        res = self.graph.rewrite_text_direct("结507 焊条", "Q355D")
        self.assertGreaterEqual(len(res.scc_cycles_broken), 1)
        cycle_nodes = [set(c.scc_nodes) for c in res.scc_cycles_broken]
        self.assertTrue(any({"J507", "结507", "E5015"}.issubset(nodes) for nodes in cycle_nodes))
        cand_codes = [c.code for c in res.candidates]
        self.assertIn("E5015", cand_codes)
        self.assertIn("E7018", cand_codes)

    def test_blocks_low_hydrogen_to_acidic_downgrade(self) -> None:
        """Constrained beam search blocks E7018/E5015 -> J422/E4303 acidic downgrade."""
        res = self.graph.rewrite_text_direct("Q460D低温接头 结507 能否代用422焊条", "Q460D")
        cand_codes = {c.code for c in res.candidates}
        self.assertNotIn("E4303", cand_codes)
        self.assertGreaterEqual(len(res.blocked_downgrades), 1)
        blocked_targets = {b.target_node for b in res.blocked_downgrades}
        self.assertTrue(bool(blocked_targets & {"J422", "E4303"}))

    def test_config_hash_invalidation_evicts_cache_and_rejects_stale(self) -> None:
        """invalidate_on_config_change clears cache and rejects stale config_hash."""
        first = self.graph.rewrite_text_direct("极地7018 焊条", "Q355D")
        self.assertFalse(first.cache_hit)
        second = self.graph.rewrite_text_direct("极地7018 焊条", "Q355D")
        self.assertTrue(second.cache_hit)
        old_hash = first.config_hash

        inv_report = self.graph.invalidate_on_config_change(
            new_config_hash="deadbeefcafebabe",
            version_tag="dict-v2026.12.05-arctic",
            extra_aliases=[("极地7018", "E7018-1")],
        )
        self.assertGreaterEqual(inv_report["evicted_entries"], 1)
        self.assertEqual(self.graph.cache_size, 0)
        self.assertEqual(self.graph.active_config_hash, "deadbeefcafebabe")

        with self.assertRaises(ConfigHashMismatchError):
            self.graph.rewrite_text_direct("极地7018 焊条", "Q355D", expected_config_hash=old_hash)

        fresh = self.graph.rewrite_text_direct(
            "极地7018 焊条", "Q355D", expected_config_hash="deadbeefcafebabe"
        )
        self.assertFalse(fresh.cache_hit)
        self.assertIn("E7018-1", [c.code for c in fresh.candidates])

    def test_wire_cycle_er50_6_and_er70s_6_terminates(self) -> None:
        """Cyclic solid wire aliases ER50-6 <-> ER70S-6 terminate cleanly."""
        res = self.graph.rewrite_text_direct("二保实芯丝 ER70S-6", "Q355B")
        self.assertEqual(res.candidates[0].code, "ER50-6")

    def test_mild_steel_allows_acidic_when_explicitly_requested(self) -> None:
        """Q355B at room temp allows J422/E4303 when queried directly without low-H source."""
        res = self.graph.rewrite_text_direct("422焊条", "Q355B")
        self.assertIn("E4303", [c.code for c in res.candidates])

    def test_high_strength_q460e_selects_e8018_g(self) -> None:
        """High-strength Q460E resolves 460高强低氢条 to E8018-G / E5515-G."""
        res = self.graph.rewrite_text_direct("460高强低氢条", "Q460E")
        codes = [c.code for c in res.candidates]
        self.assertIn("E8018-G", codes)

    def test_list_specs_returns_catalog_consumables(self) -> None:
        """list_specs exposes all standard filler metal records."""
        specs = self.graph.list_specs()
        self.assertGreaterEqual(len(specs), 10)
        self.assertTrue(any(s.code == "E7018-1" for s in specs))

    def test_dissimilar_joint_seeds_equal_match_with_high_side(self) -> None:
        """Low-strength query seed does not prevent high-strength joint candidates appearing."""
        joint = self.metal_norm.normalize_pair("Q355B", "Q460D", service_temp_c=-20)
        metal = joint.governing_base_metal()
        lex = self.lexer.tokenize("异种钢对接 507焊条")
        res = self.graph.rewrite_query(
            lex, metal, service_temp_c=-20, dissimilar_joint=joint
        )
        codes = [c.code for c in res.candidates]
        self.assertIn("E8018-G", codes)
        self.assertIn("E5515-G", codes)
        e8018 = next(c for c in res.candidates if c.code == "E8018-G")
        self.assertGreater(e8018.metallurgical_fit, 0.5)

    def test_dissimilar_joint_blocks_acidic_under_low_hydrogen_rule(self) -> None:
        """Cold dissimilar joint enables low-hydrogen rule, blocking acidic seeds."""
        joint = self.metal_norm.normalize_pair("Q355B", "Q460D", service_temp_c=-40)
        metal = joint.governing_base_metal()
        lex = self.lexer.tokenize("异种钢对接 422焊条")
        res = self.graph.rewrite_query(lex, metal, service_temp_c=-40, dissimilar_joint=joint)
        self.assertNotIn("E4303", [c.code for c in res.candidates])
        self.assertGreaterEqual(len(res.blocked_downgrades), 1)

    def test_explicit_low_service_temp_enables_low_hydrogen_rule(self) -> None:
        """Explicit sub-zero service temperature alone activates the low-H mask."""
        metal = self.metal_norm.normalize("Q355B")
        lex = self.lexer.tokenize("422焊条")
        res = self.graph.rewrite_query(lex, metal, service_temp_c=-30)
        self.assertNotIn("E4303", [c.code for c in res.candidates])


if __name__ == "__main__":
    unittest.main()
