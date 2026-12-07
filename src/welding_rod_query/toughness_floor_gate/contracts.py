"""Data contracts for M4 toughness_floor_gate."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ToughnessPolicyProfile:
    """Active impact energy and hydrogen ceiling thresholds bound to config_hash."""

    config_hash: str
    version_tag: str
    temperature_c_floors: dict[int, float]
    grade_overrides: dict[str, dict[str, object]]
    strict_kv2_margin_joules: float = 0.0
    strict_hydrogen_margin_ml: float = 0.0
    default_max_hydrogen_ml: float = 5.0


@dataclass(frozen=True)
class ToughnessBlockTicket:
    """Structured rejection ticket when a filler metal fails KV2 or hydrogen limits."""

    ticket_id: str
    filler_code: str
    canonical_grade: str
    service_temp_c: int
    actual_kv2_joules: float
    required_kv2_joules: float
    kv2_shortfall_joules: float
    actual_hydrogen_ml: float
    max_hydrogen_ml: float
    hydrogen_excess_ml: float
    violation_codes: tuple[str, ...]
    config_hash: str
    version_tag: str

    def to_dict(self) -> dict[str, object]:
        """Serialize low-toughness block ticket into JSON-compatible dict."""
        return {
            "ticket_id": self.ticket_id,
            "filler_code": self.filler_code,
            "canonical_grade": self.canonical_grade,
            "service_temp_c": self.service_temp_c,
            "actual_kv2_joules": round(self.actual_kv2_joules, 2),
            "required_kv2_joules": round(self.required_kv2_joules, 2),
            "kv2_shortfall_joules": round(self.kv2_shortfall_joules, 2),
            "actual_hydrogen_ml": round(self.actual_hydrogen_ml, 2),
            "max_hydrogen_ml": round(self.max_hydrogen_ml, 2),
            "hydrogen_excess_ml": round(self.hydrogen_excess_ml, 2),
            "violation_codes": list(self.violation_codes),
            "config_hash": self.config_hash,
            "version_tag": self.version_tag,
        }


@dataclass(frozen=True)
class PassedFillerEvaluation:
    """Compliant filler metal candidate passing KV2, hydrogen, and strength gates."""

    filler_code: str
    actual_kv2_joules: float
    required_kv2_joules: float
    kv2_margin_joules: float
    actual_hydrogen_ml: float
    max_hydrogen_ml: float
    hydrogen_margin_ml: float
    margin_ratio: float


@dataclass(frozen=True)
class ToughnessGateResult:
    """Gate evaluation summary containing passed candidates and block tickets."""

    config_hash: str
    version_tag: str
    canonical_grade: str
    service_temp_c: int
    required_kv2_joules: float
    max_hydrogen_ml: float
    passed: tuple[PassedFillerEvaluation, ...] = field(default_factory=tuple)
    blocked_tickets: tuple[ToughnessBlockTicket, ...] = field(default_factory=tuple)
    dissimilar_joint: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize gate evaluation result into JSON-compatible dict."""
        return {
            "config_hash": self.config_hash,
            "version_tag": self.version_tag,
            "canonical_grade": self.canonical_grade,
            "service_temp_c": self.service_temp_c,
            "required_kv2_joules": round(self.required_kv2_joules, 2),
            "max_hydrogen_ml": round(self.max_hydrogen_ml, 2),
            "dissimilar_joint": self.dissimilar_joint,
            "passed": [
                {
                    "filler_code": item.filler_code,
                    "actual_kv2_joules": round(item.actual_kv2_joules, 2),
                    "kv2_margin_joules": round(item.kv2_margin_joules, 2),
                    "actual_hydrogen_ml": round(item.actual_hydrogen_ml, 2),
                    "hydrogen_margin_ml": round(item.hydrogen_margin_ml, 2),
                    "margin_ratio": round(item.margin_ratio, 4),
                }
                for item in self.passed
            ],
            "blocked_tickets": [ticket.to_dict() for ticket in self.blocked_tickets],
        }
