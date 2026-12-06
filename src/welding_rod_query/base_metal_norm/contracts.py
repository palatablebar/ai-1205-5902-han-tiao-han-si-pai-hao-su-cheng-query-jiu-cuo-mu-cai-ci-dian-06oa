"""Data contracts for M2 base_metal_norm."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class BaseMetalMetadata:
    """Metallurgical baseline metadata for a structural steel grade."""

    grade: str
    standard: str
    yield_mpa: int
    impact_temp_c: int
    is_legacy: bool = False


@dataclass(frozen=True)
class EquivalenceClass:
    """Merged alias equivalence set with deterministically elected representative."""

    canonical_grade: str
    standard: str
    yield_mpa: int
    impact_temp_c: int
    members: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class NormalizedBaseMetal:
    """Normalized base metal resolution result for downstream filler selection."""

    raw_input: str
    canonical_grade: str
    standard: str
    yield_mpa: int
    default_impact_temp_c: int
    matched: bool
    equivalence_members: tuple[str, ...] = field(default_factory=tuple)
    equivalence_fingerprint: str = ""

    def to_dict(self) -> dict[str, object]:
        """Serialize normalized steel grade result to JSON-friendly dict."""
        return {
            "raw_input": self.raw_input,
            "canonical_grade": self.canonical_grade,
            "standard": self.standard,
            "yield_mpa": self.yield_mpa,
            "default_impact_temp_c": self.default_impact_temp_c,
            "matched": self.matched,
            "equivalence_members": list(self.equivalence_members),
            "equivalence_fingerprint": self.equivalence_fingerprint,
        }
