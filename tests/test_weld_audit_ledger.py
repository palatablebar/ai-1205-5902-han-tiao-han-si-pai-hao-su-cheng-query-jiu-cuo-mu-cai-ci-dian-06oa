"""Unit tests for M7 weld_audit_ledger."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from welding_rod_query.arc_spec_calibrator import ArcSpecCalibratorService
from welding_rod_query.arc_spec_calibrator.contracts import CandidateFeatureVector
from welding_rod_query.base_metal_norm import BaseMetalNormService
from welding_rod_query.core import ConfigHashMismatchError, WeldSqliteStore
from welding_rod_query.electrode_code_lexer import ElectrodeLexerService
from welding_rod_query.filler_alias_graph import FillerAliasGraphService
from welding_rod_query.toughness_floor_gate import ToughnessFloorGateService
from welding_rod_query.weld_audit_ledger import WeldAuditLedgerService


class TestWeldAuditLedger(unittest.TestCase):
    """Independent tests for M7 weld_audit_ledger without HTTP server."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "ledger.db"
        self.store = WeldSqliteStore(self.db_path)
        self.lexer = ElectrodeLexerService()
        self.metal_norm = BaseMetalNormService()
        self.graph = FillerAliasGraphService()
        self.gate = ToughnessFloorGateService()
        self.calibrator = ArcSpecCalibratorService()
        self.ledger = WeldAuditLedgerService(store=self.store)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _record_sample(self, query: str, metal_raw: str, temp_c: int, ood: bool = False) -> str:
        lex = self.lexer.tokenize(query)
        metal = self.metal_norm.normalize(metal_raw)
        rw = self.graph.rewrite_query(lex, metal)
        gt = self.gate.evaluate([c.spec for c in rw.candidates], metal, service_temp_c=temp_c)
        if ood:
            cal = self.calibrator.calibrate_candidates([], 0.0, False)
        else:
            feats = [CandidateFeatureVector(c.code, 0.0, c.lexical_similarity, c.metallurgical_fit, 0.5) for c in rw.candidates]
            cal = self.calibrator.calibrate_candidates(feats, lex.domain_token_coverage, metal.matched)
        entry = self.ledger.record_execution(query, rw, gt, cal)
        return entry.trace_id

    def test_record_and_query_recent_entries(self) -> None:
        """Persist audit entry to SQLite WAL and read back accurately."""
        tid = self._record_sample("Q345B用7018焊条", "Q345B", -20)
        entries = self.ledger.list_recent_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].trace_id, tid)
        self.assertEqual(entries[0].canonical_grade, "Q355B")

    def test_summary_cache_hit_and_write_invalidation(self) -> None:
        """Summary cache hits on repeat read and invalidates on new execution write."""
        self._record_sample("Q355D用E7018", "Q355D", -20)
        s1 = self.ledger.get_summary()
        self.assertFalse(s1.cache_hit)
        self.assertEqual(s1.total_queries, 1)

        s2 = self.ledger.get_summary()
        self.assertTrue(s2.cache_hit)
        self.assertEqual(s2.total_queries, 1)

        self._record_sample("今天天气怎么样", "", 20, ood=True)
        self.assertFalse(self.ledger.has_cached_summary)
        s3 = self.ledger.get_summary()
        self.assertFalse(s3.cache_hit)
        self.assertEqual(s3.total_queries, 2)
        self.assertEqual(s3.ood_rejected_count, 1)

    def test_config_change_invalidates_ledger_summary_cache(self) -> None:
        """invalidate_on_config_change clears summary cache and updates hash."""
        self._record_sample("Q460D用E8018-G", "Q460D", -20)
        self.ledger.get_summary()
        self.assertTrue(self.ledger.has_cached_summary)

        inv = self.ledger.invalidate_on_config_change("new_hash_5902", "dict-v2026.12.05-arctic")
        self.assertTrue(inv["summary_cache_evicted"])
        self.assertFalse(self.ledger.has_cached_summary)
        self.assertEqual(self.ledger.active_config_hash, "new_hash_5902")

    def test_stale_expected_config_hash_rejected(self) -> None:
        """get_summary raises ConfigHashMismatchError on stale hash."""
        with self.assertRaises(ConfigHashMismatchError):
            self.ledger.get_summary(expected_config_hash="wrong_hash_123")

    def test_atomic_json_snapshot_export(self) -> None:
        """export_snapshot writes valid JSON atomically without leftover temp files."""
        self._record_sample("Q355NE低温-40℃ E7018-1", "Q355NE", -40)
        out_path = Path(self._tmp.name) / "exports" / "ledger_snapshot.json"
        written = self.ledger.export_snapshot(out_path)
        self.assertTrue(written.is_file())
        parsed = json.loads(written.read_text(encoding="utf-8"))
        self.assertEqual(parsed["summary"]["total_queries"], 1)
        self.assertEqual(len(parsed["entries"]), 1)
        tmp_leftovers = list(out_path.parent.glob("*.tmp"))
        self.assertEqual(tmp_leftovers, [])

    def test_ood_entry_has_empty_selected_codes(self) -> None:
        """OOD rejected query logs empty selected_codes tuple."""
        self._record_sample("订高铁票", "", 20, ood=True)
        entry = self.ledger.list_recent_entries()[0]
        self.assertTrue(entry.ood_rejected)
        self.assertEqual(entry.selected_codes, ())

    def test_blocked_tickets_aggregated_in_summary(self) -> None:
        """Summary aggregates blocked_tickets_total across queries."""
        self._record_sample("Q460E用422焊条", "Q460E", -40)
        summary = self.ledger.get_summary()
        self.assertGreaterEqual(summary.blocked_tickets_total, 1)


if __name__ == "__main__":
    unittest.main()
