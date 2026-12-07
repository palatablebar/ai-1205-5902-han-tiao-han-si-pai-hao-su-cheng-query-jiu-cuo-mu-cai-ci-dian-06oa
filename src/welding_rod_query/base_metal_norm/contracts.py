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


@dataclass(frozen=True)
class DissimilarJointNormalization:
    """Two normalized base-metal sides plus jointly governing weld constraints.

    The two sides are normalized independently first, then stored in a
    deterministic (order-independent) order. Strength governing uses the
    high-strength side for equal-match; the lower-strength side and any
    cold-crack risk still constrain the low-hydrogen requirement.
    """

    side_a: NormalizedBaseMetal
    side_b: NormalizedBaseMetal
    joint_label: str
    governing_yield_mpa: int
    governing_default_impact_temp_c: int
    strength_mismatch_mpa: int
    matched_both: bool
    cold_crack_risk: bool
    require_low_hydrogen: bool
    equivalence_fingerprint: str = ""

    @property
    def is_dissimilar(self) -> bool:
        """True when the two normalized sides resolve to distinct steel grades."""
        return self.side_a.canonical_grade != self.side_b.canonical_grade

    @property
    def governing_side(self) -> NormalizedBaseMetal:
        """Return the high-strength side used for equal-match strength design."""
        if self.side_a.yield_mpa >= self.side_b.yield_mpa:
            return self.side_a
        return self.side_b

    def governing_base_metal(self) -> NormalizedBaseMetal:
        """Synthesize a single governing base metal combining both side constraints."""
        return NormalizedBaseMetal(
            raw_input=f"{self.side_a.raw_input}|{self.side_b.raw_input}",
            canonical_grade=self.joint_label,
            standard="DISSIMILAR_JOINT",
            yield_mpa=self.governing_yield_mpa,
            default_impact_temp_c=self.governing_default_impact_temp_c,
            matched=self.matched_both,
            equivalence_members=(
                self.side_a.equivalence_members + self.side_b.equivalence_members
            ),
            equivalence_fingerprint=self.equivalence_fingerprint,
        )

    def to_dict(self) -> dict[str, object]:
        """Serialize dissimilar joint normalization into JSON-friendly dict."""
        return {
            "is_dissimilar": self.is_dissimilar,
            "joint_label": self.joint_label,
            "governing_yield_mpa": self.governing_yield_mpa,
            "governing_default_impact_temp_c": self.governing_default_impact_temp_c,
            "strength_mismatch_mpa": self.strength_mismatch_mpa,
            "matched_both": self.matched_both,
            "cold_crack_risk": self.cold_crack_risk,
            "require_low_hydrogen": self.require_low_hydrogen,
            "governing_side": self.governing_side.canonical_grade,
            "sides": [
                self.side_a.to_dict(),
                self.side_b.to_dict(),
            ],
        }
