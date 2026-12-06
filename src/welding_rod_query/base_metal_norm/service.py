"""Public service facade for M2 base_metal_norm."""

from __future__ import annotations

from typing import Any, Iterable

from welding_rod_query.core import load_project_json

from .contracts import BaseMetalMetadata, EquivalenceClass, NormalizedBaseMetal
from .steel_grade_norm import build_equivalence_classes, clean_grade_surface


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
