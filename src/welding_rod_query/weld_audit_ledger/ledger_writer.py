"""SQLite WAL ledger persistence and atomic JSON snapshot export."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from welding_rod_query.core import WeldSqliteStore, write_json_atomic

from .contracts import AuditLedgerEntry, LedgerSummarySnapshot


def generate_trace_id() -> str:
    """Generate unique deterministic-prefix trace identifier."""
    return f"trc_{uuid.uuid4().hex[:12]}"


def insert_ledger_entry(store: WeldSqliteStore, entry: AuditLedgerEntry) -> None:
    """Persist one audit entry inside a BEGIN IMMEDIATE WAL transaction."""
    payload = entry.to_dict()
    with store.begin_immediate() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO audit_ledger_entries (
                trace_id, raw_query, canonical_grade, service_temp_c,
                config_hash, version_tag, selected_codes_json,
                blocked_tickets_count, ood_rejected, free_energy,
                payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry.trace_id,
                entry.raw_query,
                entry.canonical_grade,
                entry.service_temp_c,
                entry.config_hash,
                entry.version_tag,
                json.dumps(list(entry.selected_codes), ensure_ascii=False),
                entry.blocked_tickets_count,
                1 if entry.ood_rejected else 0,
                entry.free_energy,
                json.dumps(payload, ensure_ascii=False),
                entry.created_at,
            ),
        )


def query_ledger_rows(store: WeldSqliteStore, limit: int = 200) -> list[AuditLedgerEntry]:
    """Read recent ledger entries ordered newest first."""
    conn = store.connect()
    try:
        rows = conn.execute(
            """
            SELECT trace_id, raw_query, canonical_grade, service_temp_c,
                   config_hash, version_tag, selected_codes_json,
                   blocked_tickets_count, ood_rejected, free_energy,
                   payload_json, created_at
            FROM audit_ledger_entries
            ORDER BY created_at DESC, rowid DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()

    entries: list[AuditLedgerEntry] = []
    for row in rows:
        payload: dict[str, Any] = json.loads(row["payload_json"])
        codes = tuple(str(c) for c in json.loads(row["selected_codes_json"]))
        entries.append(
            AuditLedgerEntry(
                trace_id=str(row["trace_id"]),
                raw_query=str(row["raw_query"]),
                canonical_grade=str(row["canonical_grade"]),
                service_temp_c=int(row["service_temp_c"]),
                config_hash=str(row["config_hash"]),
                version_tag=str(row["version_tag"]),
                selected_codes=codes,
                blocked_tickets_count=int(row["blocked_tickets_count"]),
                downgrade_blocks_count=int(payload.get("downgrade_blocks_count", 0)),
                ood_rejected=bool(row["ood_rejected"]),
                free_energy=float(row["free_energy"]),
                created_at=str(row["created_at"]),
            )
        )
    return entries


def build_summary_snapshot(
    store: WeldSqliteStore,
    active_config_hash: str,
    version_tag: str,
) -> LedgerSummarySnapshot:
    """Aggregate audit metrics from SQLite WAL storage."""
    conn = store.connect()
    try:
        agg_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_cnt,
                COALESCE(SUM(ood_rejected), 0) AS ood_cnt,
                COALESCE(SUM(blocked_tickets_count), 0) AS blocked_cnt
            FROM audit_ledger_entries
            """
        ).fetchone()
        grade_rows = conn.execute(
            """
            SELECT canonical_grade, COUNT(*) AS cnt
            FROM audit_ledger_entries
            GROUP BY canonical_grade
            ORDER BY cnt DESC, canonical_grade ASC
            LIMIT 10
            """
        ).fetchall()
        recent_rows = conn.execute(
            """
            SELECT trace_id, selected_codes_json
            FROM audit_ledger_entries
            ORDER BY rowid DESC
            LIMIT 25
            """
        ).fetchall()
    finally:
        conn.close()

    code_counts: dict[str, int] = {}
    recent_ids: list[str] = []
    for idx, r in enumerate(recent_rows):
        if idx < 10:
            recent_ids.append(str(r["trace_id"]))
        for code in json.loads(r["selected_codes_json"]):
            code_counts[str(code)] = code_counts.get(str(code), 0) + 1

    sorted_codes = dict(sorted(code_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10])
    top_grades = {str(r["canonical_grade"]): int(r["cnt"]) for r in grade_rows}

    return LedgerSummarySnapshot(
        active_config_hash=active_config_hash,
        version_tag=version_tag,
        total_queries=int(agg_row["total_cnt"]) if agg_row else 0,
        ood_rejected_count=int(agg_row["ood_cnt"]) if agg_row else 0,
        blocked_tickets_total=int(agg_row["blocked_cnt"]) if agg_row else 0,
        top_grades=top_grades,
        top_selected_codes=sorted_codes,
        recent_trace_ids=tuple(recent_ids),
        cache_hit=False,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )


def export_ledger_atomic_json(
    target_path: str | Path,
    summary: LedgerSummarySnapshot,
    entries: list[AuditLedgerEntry],
) -> Path:
    """Atomically write full audit snapshot to target_path via tempfile + os.replace."""
    payload = {
        "summary": summary.to_dict(),
        "entries": [e.to_dict() for e in entries],
    }
    return write_json_atomic(target_path, payload)
