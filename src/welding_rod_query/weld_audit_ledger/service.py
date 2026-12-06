"""Public service facade for M7 weld_audit_ledger."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from welding_rod_query.arc_spec_calibrator import CalibrationReport
from welding_rod_query.core import (
    ConfigHashMismatchError,
    WeldSqliteStore,
    compute_config_hash,
    load_project_json,
)
from welding_rod_query.filler_alias_graph import RewriteGraphResult
from welding_rod_query.toughness_floor_gate import ToughnessGateResult

from .contracts import AuditLedgerEntry, LedgerSummarySnapshot
from .ledger_writer import (
    build_summary_snapshot,
    export_ledger_atomic_json,
    generate_trace_id,
    insert_ledger_entry,
    query_ledger_rows,
)


class WeldAuditLedgerService:
    """Records rewrite pipeline traces, invalidates summary cache, and exports atomic JSON."""

    def __init__(
        self,
        store: WeldSqliteStore | None = None,
        initial_config_hash: str | None = None,
        initial_version_tag: str | None = None,
    ) -> None:
        self.store = store or WeldSqliteStore()
        policies: dict[str, Any] = load_project_json("configs/welding_policies.json")
        baseline = dict(policies.get("baseline_policy", {}))
        self._version_tag = initial_version_tag or str(baseline.get("version_tag", "base"))
        self._active_config_hash = initial_config_hash or compute_config_hash(baseline)
        self._cached_summary: LedgerSummarySnapshot | None = None

    @property
    def active_config_hash(self) -> str:
        """Return active config_hash bound to the audit summary cache."""
        return self._active_config_hash

    @property
    def has_cached_summary(self) -> bool:
        """Expose summary cache state for invalidation verification."""
        return self._cached_summary is not None

    def invalidate_on_config_change(
        self,
        new_config_hash: str,
        version_tag: str,
    ) -> dict[str, object]:
        """Evict cached rollup summary when dictionary rollout config_hash changes."""
        old_hash = self._active_config_hash
        was_cached = self._cached_summary is not None
        self._active_config_hash = new_config_hash
        self._version_tag = version_tag
        self._cached_summary = None
        return {
            "module": "weld_audit_ledger",
            "old_config_hash": old_hash,
            "new_config_hash": new_config_hash,
            "version_tag": version_tag,
            "summary_cache_evicted": was_cached,
        }

    def record_execution(
        self,
        raw_query: str,
        rewrite_result: RewriteGraphResult,
        toughness_result: ToughnessGateResult,
        calibration_report: CalibrationReport,
    ) -> AuditLedgerEntry:
        """Persist query decision trace and invalidate cached summary."""
        if calibration_report.is_ood:
            selected: tuple[str, ...] = ()
        else:
            passed_codes = {p.filler_code for p in toughness_result.passed}
            selected = tuple(
                c.code for c in calibration_report.candidates if c.code in passed_codes
            )

        entry = AuditLedgerEntry(
            trace_id=generate_trace_id(),
            raw_query=raw_query,
            canonical_grade=toughness_result.canonical_grade,
            service_temp_c=toughness_result.service_temp_c,
            config_hash=rewrite_result.config_hash,
            version_tag=rewrite_result.version_tag,
            selected_codes=selected,
            blocked_tickets_count=len(toughness_result.blocked_tickets),
            downgrade_blocks_count=len(rewrite_result.blocked_downgrades),
            ood_rejected=calibration_report.is_ood,
            free_energy=calibration_report.free_energy,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        insert_ledger_entry(self.store, entry)
        self._cached_summary = None
        return entry

    def get_summary(self, expected_config_hash: str | None = None) -> LedgerSummarySnapshot:
        """Return cached or freshly aggregated summary bound to active config_hash."""
        if expected_config_hash is not None and expected_config_hash != self._active_config_hash:
            raise ConfigHashMismatchError(
                expected_hash=expected_config_hash,
                actual_hash=self._active_config_hash,
                module_name="weld_audit_ledger",
            )

        if self._cached_summary is not None:
            return LedgerSummarySnapshot(
                active_config_hash=self._cached_summary.active_config_hash,
                version_tag=self._cached_summary.version_tag,
                total_queries=self._cached_summary.total_queries,
                ood_rejected_count=self._cached_summary.ood_rejected_count,
                blocked_tickets_total=self._cached_summary.blocked_tickets_total,
                top_grades=self._cached_summary.top_grades,
                top_selected_codes=self._cached_summary.top_selected_codes,
                recent_trace_ids=self._cached_summary.recent_trace_ids,
                cache_hit=True,
                generated_at=self._cached_summary.generated_at,
            )

        fresh = build_summary_snapshot(
            store=self.store,
            active_config_hash=self._active_config_hash,
            version_tag=self._version_tag,
        )
        self._cached_summary = fresh
        return fresh

    def list_recent_entries(self, limit: int = 50) -> list[AuditLedgerEntry]:
        """Fetch recent audit entries from SQLite WAL store."""
        return query_ledger_rows(self.store, limit=limit)

    def export_snapshot(self, target_path: str | Path, limit: int = 200) -> Path:
        """Export current summary and entries atomically to disk."""
        summary = self.get_summary()
        entries = self.list_recent_entries(limit=limit)
        return export_ledger_atomic_json(target_path, summary, entries)
