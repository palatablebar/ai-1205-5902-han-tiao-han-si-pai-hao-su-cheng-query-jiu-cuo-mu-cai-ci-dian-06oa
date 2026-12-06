"""Public service facade for M6 weld_dict_rollout."""

from __future__ import annotations

from typing import Any, Callable

from welding_rod_query.core import WeldSqliteStore, load_project_json
from welding_rod_query.filler_alias_graph import FillerAliasGraphService
from welding_rod_query.toughness_floor_gate import ToughnessFloorGateService
from welding_rod_query.weld_audit_ledger import WeldAuditLedgerService

from .canary_store import (
    apply_revision_transition,
    ensure_baseline_revision,
    fetch_baseline_policy_row,
    fetch_revision_history,
    write_rollout_snapshot,
)
from .contracts import RolloutRevisionRecord, RolloutState, RolloutTransitionResult

_TARGET_MODULES = ("filler_alias_graph", "toughness_floor_gate", "weld_audit_ledger")


class WeldDictRolloutService:
    """Orchestrates optimistic-locked canary rollouts and broadcasts config_hash invalidation."""

    def __init__(
        self,
        store: WeldSqliteStore | None = None,
        alias_service: FillerAliasGraphService | None = None,
        toughness_service: ToughnessFloorGateService | None = None,
        ledger_service: WeldAuditLedgerService | None = None,
    ) -> None:
        self.store = store or WeldSqliteStore()
        policies: dict[str, Any] = load_project_json("configs/welding_policies.json")
        self._baseline_policy: dict[str, Any] = dict(policies.get("baseline_policy", {}))
        self._canary_presets: dict[str, Any] = dict(policies.get("canary_presets", {}))

        self.alias_service = alias_service
        self.toughness_service = toughness_service
        self.ledger_service = ledger_service
        self._extra_listeners: list[Callable[[str, str], dict[str, object]]] = []

        self._active_state = ensure_baseline_revision(self.store, self._baseline_policy)
        self._sync_bound_modules(self._active_state)

    def register_listener(self, callback: Callable[[str, str], dict[str, object]]) -> None:
        """Attach an additional cache-invalidation hook receiving (config_hash, version_tag)."""
        self._extra_listeners.append(callback)

    @property
    def active_state(self) -> RolloutState:
        """Return currently active rollout state."""
        return self._active_state

    def refresh_state(self) -> RolloutState:
        """Reload current state from SQLite WAL store."""
        self._active_state = ensure_baseline_revision(self.store, self._baseline_policy)
        return self._active_state

    def _sync_bound_modules(self, state: RolloutState) -> tuple[dict[str, object], ...]:
        """Broadcast config_hash invalidation across M3, M4, M7 and custom hooks."""
        reports: list[dict[str, object]] = []
        extra_aliases = [
            (str(pair[0]), str(pair[1]))
            for pair in state.policy_payload.get("extra_aliases", [])
            if len(pair) == 2
        ]

        if self.alias_service is not None:
            reports.append(
                self.alias_service.invalidate_on_config_change(
                    new_config_hash=state.config_hash,
                    version_tag=state.version_tag,
                    extra_aliases=extra_aliases,
                )
            )
        if self.toughness_service is not None:
            reports.append(
                self.toughness_service.invalidate_on_config_change(
                    new_config_hash=state.config_hash,
                    version_tag=state.version_tag,
                    policy_payload=state.policy_payload,
                )
            )
        if self.ledger_service is not None:
            reports.append(
                self.ledger_service.invalidate_on_config_change(
                    new_config_hash=state.config_hash,
                    version_tag=state.version_tag,
                )
            )
        for listener in self._extra_listeners:
            reports.append(listener(state.config_hash, state.version_tag))

        return tuple(reports)

    def publish_canary(
        self,
        expected_revision: int,
        version_tag: str = "dict-v2026.12.05-arctic",
        canary_percent: int = 25,
        policy_overrides: dict[str, Any] | None = None,
        operator: str = "welding_admin",
        reason: str = "canary rollout publish",
    ) -> RolloutTransitionResult:
        """Publish a canary dictionary version with BEGIN IMMEDIATE optimistic locking."""
        merged = dict(self._baseline_policy)
        preset = self._canary_presets.get(version_tag)
        if isinstance(preset, dict):
            merged.update(preset)
        if policy_overrides:
            merged.update(policy_overrides)

        new_state, parent_rev = apply_revision_transition(
            store=self.store,
            expected_revision=expected_revision,
            action="PUBLISH_CANARY",
            version_tag=version_tag,
            canary_percent=canary_percent,
            status="CANARY_ACTIVE" if canary_percent < 100 else "FULL_ACTIVE",
            policy_payload=merged,
            operator=operator,
            reason=reason,
            target_modules=_TARGET_MODULES,
        )
        self._active_state = new_state
        write_rollout_snapshot(self.store, new_state)
        invalidated = self._sync_bound_modules(new_state)
        return RolloutTransitionResult(
            state=new_state,
            action="PUBLISH_CANARY",
            parent_revision=parent_rev,
            invalidated_modules=invalidated,
        )

    def revert_canary(
        self,
        expected_revision: int,
        operator: str = "welding_admin",
        reason: str = "manual canary rollback",
    ) -> RolloutTransitionResult:
        """Roll back to baseline policy under optimistic lock and invalidate all caches."""
        baseline = fetch_baseline_policy_row(self.store) or dict(self._baseline_policy)
        version_tag = str(baseline.get("version_tag", "dict-v2026.12.01-base"))
        new_state, parent_rev = apply_revision_transition(
            store=self.store,
            expected_revision=expected_revision,
            action="REVERT_CANARY",
            version_tag=version_tag,
            canary_percent=0,
            status="REVERTED_TO_BASELINE",
            policy_payload=baseline,
            operator=operator,
            reason=reason,
            target_modules=_TARGET_MODULES,
        )
        self._active_state = new_state
        write_rollout_snapshot(self.store, new_state)
        invalidated = self._sync_bound_modules(new_state)
        return RolloutTransitionResult(
            state=new_state,
            action="REVERT_CANARY",
            parent_revision=parent_rev,
            invalidated_modules=invalidated,
        )

    def trip_circuit_breaker(
        self,
        expected_revision: int,
        reason: str = "high block rate circuit break",
    ) -> RolloutTransitionResult:
        """Emergency circuit breaker reverting active canary to safe baseline."""
        baseline = fetch_baseline_policy_row(self.store) or dict(self._baseline_policy)
        version_tag = str(baseline.get("version_tag", "dict-v2026.12.01-base"))
        new_state, parent_rev = apply_revision_transition(
            store=self.store,
            expected_revision=expected_revision,
            action="CIRCUIT_BREAK",
            version_tag=version_tag,
            canary_percent=0,
            status="CIRCUIT_BROKEN_BASELINE",
            policy_payload=baseline,
            operator="circuit_breaker",
            reason=reason,
            target_modules=_TARGET_MODULES,
        )
        self._active_state = new_state
        write_rollout_snapshot(self.store, new_state)
        invalidated = self._sync_bound_modules(new_state)
        return RolloutTransitionResult(
            state=new_state,
            action="CIRCUIT_BREAK",
            parent_revision=parent_rev,
            invalidated_modules=invalidated,
        )

    def history(self, limit: int = 20) -> list[RolloutRevisionRecord]:
        """Return recent rollout revision history."""
        return fetch_revision_history(self.store, limit=limit)
