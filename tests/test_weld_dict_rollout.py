"""Unit tests for M6 weld_dict_rollout."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from welding_rod_query.core import OptimisticLockConflictError, WeldSqliteStore
from welding_rod_query.filler_alias_graph import FillerAliasGraphService
from welding_rod_query.toughness_floor_gate import ToughnessFloorGateService
from welding_rod_query.weld_audit_ledger import WeldAuditLedgerService
from welding_rod_query.weld_dict_rollout import WeldDictRolloutService


class TestWeldDictRollout(unittest.TestCase):
    """Independent tests for M6 weld_dict_rollout without HTTP server."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "rollout.db"
        self.store = WeldSqliteStore(self.db_path)
        self.alias = FillerAliasGraphService()
        self.gate = ToughnessFloorGateService()
        self.ledger = WeldAuditLedgerService(store=self.store)
        self.rollout = WeldDictRolloutService(
            store=self.store,
            alias_service=self.alias,
            toughness_service=self.gate,
            ledger_service=self.ledger,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sqlite_wal_mode_enabled(self) -> None:
        """SQLite WAL journal mode is active on rollout store."""
        self.assertEqual(self.store.read_journal_mode(), "wal")
        self.assertEqual(self.rollout.active_state.revision, 1)

    def test_begin_immediate_optimistic_lock_rejects_stale_revision(self) -> None:
        """Stale expected_revision fails atomically with OptimisticLockConflictError."""
        res = self.rollout.publish_canary(expected_revision=1, canary_percent=25)
        self.assertEqual(res.state.revision, 2)

        with self.assertRaises(OptimisticLockConflictError) as ctx:
            self.rollout.publish_canary(expected_revision=1, canary_percent=50)
        self.assertEqual(ctx.exception.expected_revision, 1)
        self.assertEqual(ctx.exception.actual_revision, 2)
        self.assertEqual(self.rollout.active_state.revision, 2)

    def test_publish_and_revert_broadcast_config_hash_to_three_modules(self) -> None:
        """Publish/revert broadcasts new config_hash to M3, M4, and M7."""
        base_hash = self.rollout.active_state.config_hash
        self.assertEqual(self.alias.active_config_hash, base_hash)
        self.assertEqual(self.gate.active_config_hash, base_hash)
        self.assertEqual(self.ledger.active_config_hash, base_hash)

        pub = self.rollout.publish_canary(expected_revision=1, canary_percent=25)
        canary_hash = pub.state.config_hash
        self.assertNotEqual(canary_hash, base_hash)
        self.assertEqual(len(pub.invalidated_modules), 3)
        self.assertEqual(self.alias.active_config_hash, canary_hash)
        self.assertEqual(self.gate.active_config_hash, canary_hash)
        self.assertEqual(self.ledger.active_config_hash, canary_hash)

        rev = self.rollout.revert_canary(expected_revision=2, reason="test rollback")
        self.assertEqual(rev.state.revision, 3)
        self.assertEqual(self.alias.active_config_hash, rev.state.config_hash)
        self.assertEqual(self.gate.active_config_hash, rev.state.config_hash)
        self.assertEqual(self.ledger.active_config_hash, rev.state.config_hash)

    def test_circuit_breaker_restores_baseline_and_notifies_listeners(self) -> None:
        """trip_circuit_breaker reverts canary to baseline and invokes custom listeners."""
        observed: list[tuple[str, str]] = []
        self.rollout.register_listener(lambda h, v: observed.append((h, v)) or {"hook": "ok"})
        self.rollout.publish_canary(expected_revision=1, canary_percent=40)
        cb = self.rollout.trip_circuit_breaker(expected_revision=2, reason="kv2 block spike")
        self.assertEqual(cb.action, "CIRCUIT_BREAK")
        self.assertEqual(cb.state.canary_percent, 0)
        self.assertEqual(len(observed), 2)

    def test_atomic_snapshot_file_written_on_transition(self) -> None:
        """Rollout transition writes valid atomic JSON snapshot alongside SQLite DB."""
        self.rollout.publish_canary(expected_revision=1, canary_percent=30)
        snap = self.db_path.parent / "rollout_active_snapshot.json"
        self.assertTrue(snap.is_file())
        data = json.loads(snap.read_text(encoding="utf-8"))
        self.assertEqual(data["revision"], 2)
        self.assertEqual(data["canary_percent"], 30)

    def test_invalid_canary_percent_raises_value_error(self) -> None:
        """Reject canary_percent outside [0, 100]."""
        with self.assertRaises(ValueError):
            self.rollout.publish_canary(expected_revision=1, canary_percent=120)

    def test_revision_history_records_parent_chain(self) -> None:
        """Revision history maintains accurate parent_revision lineage."""
        self.rollout.publish_canary(expected_revision=1, canary_percent=20)
        self.rollout.revert_canary(expected_revision=2)
        hist = self.rollout.history()
        self.assertEqual([h.revision for h in hist], [3, 2, 1])
        self.assertEqual([h.parent_revision for h in hist], [2, 1, 0])


if __name__ == "__main__":
    unittest.main()
