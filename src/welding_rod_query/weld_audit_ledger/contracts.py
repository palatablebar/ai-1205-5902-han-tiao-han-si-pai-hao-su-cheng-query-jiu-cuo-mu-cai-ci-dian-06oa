"""Data contracts for M7 weld_audit_ledger."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AuditLedgerEntry:
    """Persistent audit record capturing a full welding query rewrite decision."""

    trace_id: str
    raw_query: str
    canonical_grade: str
    service_temp_c: int
    config_hash: str
    version_tag: str
    selected_codes: tuple[str, ...]
    blocked_tickets_count: int
    downgrade_blocks_count: int
    ood_rejected: bool
    free_energy: float
    created_at: str

    def to_dict(self) -> dict[str, object]:
        """Serialize audit ledger entry into JSON-compatible dictionary."""
        return {
            "trace_id": self.trace_id,
            "raw_query": self.raw_query,
            "canonical_grade": self.canonical_grade,
            "service_temp_c": self.service_temp_c,
            "config_hash": self.config_hash,
            "version_tag": self.version_tag,
            "selected_codes": list(self.selected_codes),
            "blocked_tickets_count": self.blocked_tickets_count,
            "downgrade_blocks_count": self.downgrade_blocks_count,
            "ood_rejected": self.ood_rejected,
            "free_energy": round(self.free_energy, 6),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class LedgerSummarySnapshot:
    """Cached audit summary aggregates bound to active dictionary config_hash."""

    active_config_hash: str
    version_tag: str
    total_queries: int
    ood_rejected_count: int
    blocked_tickets_total: int
    top_grades: dict[str, int] = field(default_factory=dict)
    top_selected_codes: dict[str, int] = field(default_factory=dict)
    recent_trace_ids: tuple[str, ...] = field(default_factory=tuple)
    cache_hit: bool = False
    generated_at: str = ""

    def to_dict(self) -> dict[str, object]:
        """Serialize summary snapshot into JSON-compatible dict."""
        return {
            "active_config_hash": self.active_config_hash,
            "version_tag": self.version_tag,
            "total_queries": self.total_queries,
            "ood_rejected_count": self.ood_rejected_count,
            "blocked_tickets_total": self.blocked_tickets_total,
            "top_grades": dict(self.top_grades),
            "top_selected_codes": dict(self.top_selected_codes),
            "recent_trace_ids": list(self.recent_trace_ids),
            "cache_hit": self.cache_hit,
            "generated_at": self.generated_at,
        }
