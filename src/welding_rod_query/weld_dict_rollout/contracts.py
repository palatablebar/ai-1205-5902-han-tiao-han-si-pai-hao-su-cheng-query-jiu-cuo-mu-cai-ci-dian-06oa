"""Data contracts for M6 weld_dict_rollout."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RolloutState:
    """Currently active dictionary rollout state persisted in SQLite WAL."""

    revision: int
    version_tag: str
    config_hash: str
    canary_percent: int
    status: str
    policy_payload: dict[str, Any]
    updated_at: str
    journal_mode: str = "wal"

    def to_dict(self) -> dict[str, object]:
        """Serialize rollout state into JSON-compatible dictionary."""
        return {
            "revision": self.revision,
            "version_tag": self.version_tag,
            "config_hash": self.config_hash,
            "canary_percent": self.canary_percent,
            "status": self.status,
            "updated_at": self.updated_at,
            "journal_mode": self.journal_mode,
            "policy_payload": dict(self.policy_payload),
        }


@dataclass(frozen=True)
class RolloutRevisionRecord:
    """Immutable audit row for a single canary publish/revert/circuit-break transition."""

    revision: int
    parent_revision: int
    action: str
    version_tag: str
    config_hash: str
    canary_percent: int
    operator: str
    reason: str
    created_at: str


@dataclass(frozen=True)
class RolloutTransitionResult:
    """Result returned by publish_canary, revert_canary, or trip_circuit_breaker."""

    state: RolloutState
    action: str
    parent_revision: int
    invalidated_modules: tuple[dict[str, object], ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        """Serialize rollout transition result into JSON-compatible dictionary."""
        return {
            "action": self.action,
            "parent_revision": self.parent_revision,
            "state": self.state.to_dict(),
            "invalidated_modules": list(self.invalidated_modules),
        }
