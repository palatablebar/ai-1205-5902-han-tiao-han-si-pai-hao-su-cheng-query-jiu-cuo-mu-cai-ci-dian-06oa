"""Public service facade for M2 base_metal_norm."""

from __future__ import annotations

from typing import Any, Iterable

from welding_rod_query.core import load_project_json

from .contracts import (
    BaseMetalMetadata,
    DissimilarJointNormalization,
    EquivalenceClass,
    NormalizedBaseMetal,
)
from .steel_grade_norm import build_equivalence_classes, clean_grade_surface

_COLD_CRACK_STRENGTH_MISMATCH_MPA = 70
_COLD_CRACK_HIGH_YIELD_MPA = 460
_LOW_HYDROGEN_MIN_YIELD_MPA = 420


class BaseMetalNormService:
    """Normalizes steel base metal aliases using order-invariant Union-Find classes."""

    def __init__(
        self,
        alias_pairs: Iterable[tuple[str, str]] | None = None,
        metadata_records: Iterable[BaseMetalMetadata] | None = None,
        standard_priority: dict[str, int] | None = None,
    ) -> None:
        if alias_pairs is None or metadata_records is None:
            loaded_pairs, loaded_meta, loaded_prio = self._load_default_catalog()
            if alias_pairs is None:
                alias_pairs = loaded_pairs
            if metadata_records is None:
                metadata_records = loaded_meta
            if standard_priority is None:
                standard_priority = loaded_prio

        self._classes, self._lookup, self._fingerprint = build_equivalence_classes(
            alias_pairs=alias_pairs,
            metadata_records=metadata_records,
            standard_priority=standard_priority,
        )

    @staticmethod
    def _load_default_catalog() -> tuple[list[tuple[str, str]], list[BaseMetalMetadata], dict[str, int]]:
        catalog: dict[str, Any] = load_project_json("sample_data/filler_metal_catalog.json")
        defaults: dict[str, Any] = load_project_json("configs/welding_defaults.json")
        pairs: list[tuple[str, str]] = []
        meta_list: list[BaseMetalMetadata] = []
        for entry in catalog.get("base_metal_aliases", []):
            grade = str(entry["grade"])
            meta_list.append(
                BaseMetalMetadata(
                    grade=grade,
                    standard=str(entry["standard"]),
                    yield_mpa=int(entry["yield_mpa"]),
                    impact_temp_c=int(entry["impact_temp_c"]),
                    is_legacy=False,
                )
            )
            pairs.append((grade, grade))
            for alias in entry.get("aliases", []):
                pairs.append((grade, str(alias)))
        priority = {str(k): int(v) for k, v in defaults.get("grade_standard_priority", {}).items()}
        return pairs, meta_list, priority

    @property
    def equivalence_fingerprint(self) -> str:
        """Return SHA-256 fingerprint of all merged equivalence classes."""
        return self._fingerprint

    def list_classes(self) -> list[EquivalenceClass]:
        """Return deterministically sorted list of base-metal equivalence classes."""
        return [self._classes[k] for k in sorted(self._classes)]

    def normalize(self, raw_grade: str) -> NormalizedBaseMetal:
        """Map any base metal alias string to its canonical steel grade."""
        if not raw_grade or not raw_grade.strip():
            return NormalizedBaseMetal(
                raw_input=raw_grade,
                canonical_grade="UNKNOWN",
                standard="UNKNOWN",
                yield_mpa=345,
                default_impact_temp_c=0,
                matched=False,
                equivalence_members=(),
                equivalence_fingerprint=self._fingerprint,
            )

        cleaned = clean_grade_surface(raw_grade)
        canonical = self._lookup.get(cleaned)
        if canonical is None:
            return NormalizedBaseMetal(
                raw_input=raw_grade,
                canonical_grade=cleaned,
                standard="UNCATALOGED",
                yield_mpa=355,
                default_impact_temp_c=-20,
                matched=False,
                equivalence_members=(cleaned,),
                equivalence_fingerprint=self._fingerprint,
            )

        eq_cls = self._classes[canonical]
        return NormalizedBaseMetal(
            raw_input=raw_grade,
            canonical_grade=eq_cls.canonical_grade,
            standard=eq_cls.standard,
            yield_mpa=eq_cls.yield_mpa,
            default_impact_temp_c=eq_cls.impact_temp_c,
            matched=True,
            equivalence_members=eq_cls.members,
            equivalence_fingerprint=self._fingerprint,
        )

    def normalize_pair(
        self,
        raw_grade_a: str,
        raw_grade_b: str,
        service_temp_c: int | None = None,
    ) -> DissimilarJointNormalization:
        """Normalize two base-metal sides independently, then bind joint-level constraints.

        Each side is resolved to its own equivalence class first. The ordering of
        the two sides is canonical (high-strength side first, then grade name), so
        swapping the raw inputs produces a byte-identical normalization result.
        Equal-match strength is governed by the high-strength side, while low-
        hydrogen and toughness constraints are inherited from both sides and any
        elevated cold-crack risk.
        """
        side_left = self.normalize(raw_grade_a)
        side_right = self.normalize(raw_grade_b)
        side_a, side_b = self._canonical_side_order(side_left, side_right)

        mismatch = abs(side_a.yield_mpa - side_b.yield_mpa)
        high_yield = max(side_a.yield_mpa, side_b.yield_mpa)
        governing_yield = high_yield
        governing_impact = min(side_a.default_impact_temp_c, side_b.default_impact_temp_c)

        cold_crack = self._cold_crack_risk(
            high_yield_mpa=high_yield,
            mismatch_mpa=mismatch,
            service_temp_c=service_temp_c,
        )
        require_low_h = self._requires_low_hydrogen(
            side_a=side_a,
            side_b=side_b,
            governing_impact_temp_c=governing_impact,
            service_temp_c=service_temp_c,
            cold_crack_risk=cold_crack,
        )

        return DissimilarJointNormalization(
            side_a=side_a,
            side_b=side_b,
            joint_label=f"{side_a.canonical_grade}/{side_b.canonical_grade}",
            governing_yield_mpa=governing_yield,
            governing_default_impact_temp_c=governing_impact,
            strength_mismatch_mpa=mismatch,
            matched_both=side_a.matched and side_b.matched,
            cold_crack_risk=cold_crack,
            require_low_hydrogen=require_low_h,
            equivalence_fingerprint=self._fingerprint,
        )

    @staticmethod
    def _canonical_side_order(
        side_left: NormalizedBaseMetal,
        side_right: NormalizedBaseMetal,
    ) -> tuple[NormalizedBaseMetal, NormalizedBaseMetal]:
        """Order sides deterministically: higher yield first, then canonical grade."""
        left_key = (-side_left.yield_mpa, side_left.canonical_grade, side_left.standard)
        right_key = (-side_right.yield_mpa, side_right.canonical_grade, side_right.standard)
        if left_key <= right_key:
            return side_left, side_right
        return side_right, side_left

    @staticmethod
    def _cold_crack_risk(
        high_yield_mpa: int,
        mismatch_mpa: int,
        service_temp_c: int | None,
    ) -> bool:
        """Flag joints whose strength mismatch and hardenability raise cold-crack risk."""
        if mismatch_mpa < _COLD_CRACK_STRENGTH_MISMATCH_MPA:
            return False
        if high_yield_mpa >= _COLD_CRACK_HIGH_YIELD_MPA:
            return True
        return service_temp_c is not None and service_temp_c <= 0

    @staticmethod
    def _requires_low_hydrogen(
        side_a: NormalizedBaseMetal,
        side_b: NormalizedBaseMetal,
        governing_impact_temp_c: int,
        service_temp_c: int | None,
        cold_crack_risk: bool,
    ) -> bool:
        """Combine both sides and low-temperature service into one low-H requirement."""
        if cold_crack_risk:
            return True
        if service_temp_c is not None and service_temp_c <= -20:
            return True
        if governing_impact_temp_c <= -20:
            return True
        return max(side_a.yield_mpa, side_b.yield_mpa) >= _LOW_HYDROGEN_MIN_YIELD_MPA
