"""Data contracts for M5 arc_spec_calibrator."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class CalibrationDecision(str, Enum):
    """Confidence and out-of-distribution acceptance verdict."""

    ACCEPT = "ACCEPT"
    LOW_CONFIDENCE_REVIEW = "LOW_CONFIDENCE_REVIEW"
    REJECT_OOD = "REJECT_OOD"


@dataclass(frozen=True)
class CandidateFeatureVector:
    """Feature input vector for scoring one candidate filler metal."""

    code: str
    raw_logit: float
    lexical_similarity: float
    metallurgical_fit: float
    toughness_margin_ratio: float


@dataclass(frozen=True)
class CalibratedCandidate:
    """Candidate filler code enriched with calibrated probability."""

    code: str
    raw_logit: float
    probability: float
    decimal_delta: float


@dataclass(frozen=True)
class CalibrationReport:
    """Calibrated distribution and free-energy OOD verdict for a query."""

    decision: CalibrationDecision
    is_ood: bool
    free_energy: float
    energy_threshold: float
    temperature: float
    logsumexp_value: float
    max_decimal_error: float
    entropy: float
    candidates: tuple[CalibratedCandidate, ...] = field(default_factory=tuple)
    rejection_reason: str = ""

    def to_dict(self) -> dict[str, object]:
        """Serialize calibration report into JSON-compatible dict."""
        return {
            "decision": self.decision.value,
            "is_ood": self.is_ood,
            "free_energy": round(self.free_energy, 6),
            "energy_threshold": round(self.energy_threshold, 6),
            "temperature": self.temperature,
            "logsumexp_value": round(self.logsumexp_value, 6),
            "max_decimal_error": self.max_decimal_error,
            "entropy": round(self.entropy, 6),
            "rejection_reason": self.rejection_reason,
            "candidates": [
                {
                    "code": c.code,
                    "raw_logit": round(c.raw_logit, 4),
                    "probability": round(c.probability, 8),
                    "decimal_delta": c.decimal_delta,
                }
                for c in self.candidates
            ],
        }
