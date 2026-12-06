"""SQLite WAL BEGIN IMMEDIATE optimistic-lock repository for dictionary rollout."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from welding_rod_query.core import (
    OptimisticLockConflictError,
    WeldSqliteStore,
    compute_config_hash,
    write_json_atomic,
)

from .contracts import RolloutRevisionRecord, RolloutState

_ACTIVE_SLOT = "primary_welding_dict"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_baseline_revision(
    store: WeldSqliteStore,
    baseline_policy: dict[str, Any],
) -> RolloutState:
    """Seed revision 1 with baseline dictionary policy if active slot does not yet exist."""
    now = _now_iso()
    version_tag = str(baseline_policy.get("version_tag", "dict-v2026.12.01-base"))
    canary_pct = int(baseline_policy.get("canary_percent", 0))
    cfg_hash = compute_config_hash(baseline_policy)
    policy_json = json.dumps(baseline_policy, ensure_ascii=False, sort_keys=True)

    with store.begin_immediate() as conn:
        row = conn.execute(
            """
            SELECT revision, version_tag, config_hash, canary_percent, status, policy_json, updated_at
            FROM dict_active_state
            WHERE slot_key = ?
            """,
            (_ACTIVE_SLOT,),
        ).fetchone()
        if row is not None:
            return RolloutState(
                revision=int(row["revision"]),
                version_tag=str(row["version_tag"]),
                config_hash=str(row["config_hash"]),
                canary_percent=int(row["canary_percent"]),
                status=str(row["status"]),
                policy_payload=json.loads(row["policy_json"]),
                updated_at=str(row["updated_at"]),
                journal_mode=store.read_journal_mode(),
            )

        conn.execute(
            """
            INSERT INTO dict_active_state (
                slot_key, revision, version_tag, config_hash,
                canary_percent, status, policy_json, updated_at
            ) VALUES (?, 1, ?, ?, ?, 'BASELINE_ACTIVE', ?, ?)
            """,
            (_ACTIVE_SLOT, version_tag, cfg_hash, canary_pct, policy_json, now),
        )
        conn.execute(
            """
            INSERT INTO dict_rollout_revisions (
                revision, parent_revision, action, version_tag, config_hash,
                canary_percent, policy_json, operator, reason, created_at
            ) VALUES (1, 0, 'INIT_BASELINE', ?, ?, ?, ?, 'system', 'initial baseline seed', ?)
            """,
            (version_tag, cfg_hash, canary_pct, policy_json, now),
        )

    return RolloutState(
        revision=1,
        version_tag=version_tag,
        config_hash=cfg_hash,
        canary_percent=canary_pct,
        status="BASELINE_ACTIVE",
        policy_payload=dict(baseline_policy),
        updated_at=now,
        journal_mode=store.read_journal_mode(),
    )


def apply_revision_transition(
    store: WeldSqliteStore,
    expected_revision: int,
    action: str,
    version_tag: str,
    canary_percent: int,
    status: str,
    policy_payload: dict[str, Any],
    operator: str,
    reason: str,
    target_modules: tuple[str, ...],
) -> tuple[RolloutState, int]:
    """Perform optimistic-lock revision increment inside BEGIN IMMEDIATE transaction."""
    if not (0 <= canary_percent <= 100):
        raise ValueError(f"canary_percent must be between 0 and 100, got {canary_percent}")

    now = _now_iso()
    enriched_policy = dict(policy_payload)
    enriched_policy["version_tag"] = version_tag
    enriched_policy["canary_percent"] = canary_percent
    cfg_hash = compute_config_hash(enriched_policy)
    policy_json = json.dumps(enriched_policy, ensure_ascii=False, sort_keys=True)

    with store.begin_immediate() as conn:
        current = conn.execute(
            "SELECT revision FROM dict_active_state WHERE slot_key = ?",
            (_ACTIVE_SLOT,),
        ).fetchone()
        if current is None:
            raise OptimisticLockConflictError(expected_revision, 0, "Active rollout slot uninitialized")
        actual_rev = int(current["revision"])
        if actual_rev != expected_revision:
            raise OptimisticLockConflictError(expected_revision, actual_rev)

        next_rev = actual_rev + 1
        conn.execute(
            """
            UPDATE dict_active_state
            SET revision = ?, version_tag = ?, config_hash = ?,
                canary_percent = ?, status = ?, policy_json = ?, updated_at = ?
            WHERE slot_key = ?
            """,
            (next_rev, version_tag, cfg_hash, canary_percent, status, policy_json, now, _ACTIVE_SLOT),
        )
        conn.execute(
            """
            INSERT INTO dict_rollout_revisions (
                revision, parent_revision, action, version_tag, config_hash,
                canary_percent, policy_json, operator, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                next_rev,
                actual_rev,
                action,
                version_tag,
                cfg_hash,
                canary_percent,
                policy_json,
                operator,
                reason,
                now,
            ),
        )
        for mod_name in target_modules:
            conn.execute(
                """
                INSERT INTO cache_invalidation_events (
                    revision, config_hash, version_tag, target_module, status, created_at
                ) VALUES (?, ?, ?, ?, 'BROADCASTED', ?)
                """,
                (next_rev, cfg_hash, version_tag, mod_name, now),
            )

    new_state = RolloutState(
        revision=next_rev,
        version_tag=version_tag,
        config_hash=cfg_hash,
        canary_percent=canary_percent,
        status=status,
        policy_payload=enriched_policy,
        updated_at=now,
        journal_mode=store.read_journal_mode(),
    )
    return new_state, actual_rev


def fetch_revision_history(store: WeldSqliteStore, limit: int = 20) -> list[RolloutRevisionRecord]:
    """Read revision audit trail ordered newest first."""
    conn = store.connect()
    try:
        rows = conn.execute(
            """
            SELECT revision, parent_revision, action, version_tag, config_hash,
                   canary_percent, operator, reason, created_at
            FROM dict_rollout_revisions
            ORDER BY revision DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()

    return [
        RolloutRevisionRecord(
            revision=int(r["revision"]),
            parent_revision=int(r["parent_revision"]),
            action=str(r["action"]),
            version_tag=str(r["version_tag"]),
            config_hash=str(r["config_hash"]),
            canary_percent=int(r["canary_percent"]),
            operator=str(r["operator"]),
            reason=str(r["reason"]),
            created_at=str(r["created_at"]),
        )
        for r in rows
    ]


def fetch_baseline_policy_row(store: WeldSqliteStore) -> dict[str, Any]:
    """Load revision 1 baseline policy payload from SQLite revision history."""
    conn = store.connect()
    try:
        row = conn.execute(
            "SELECT policy_json FROM dict_rollout_revisions WHERE revision = 1"
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return {}
    return dict(json.loads(row["policy_json"]))


def write_rollout_snapshot(store: WeldSqliteStore, state: RolloutState) -> Path:
    """Persist atomic JSON copy of active rollout state alongside SQLite DB."""
    snapshot_path = store.db_path.parent / "rollout_active_snapshot.json"
    return write_json_atomic(snapshot_path, state.to_dict())
