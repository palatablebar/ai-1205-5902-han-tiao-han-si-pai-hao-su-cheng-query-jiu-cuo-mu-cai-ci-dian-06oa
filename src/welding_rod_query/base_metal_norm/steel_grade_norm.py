"""Union-Find equivalence clustering and deterministic representative election."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Iterable

from .contracts import BaseMetalMetadata, EquivalenceClass

DEFAULT_STANDARD_PRIORITY: dict[str, int] = {
    "GB/T 1591": 1,
    "GB/T 714": 2,
    "EN 10025": 3,
    "ASTM A572": 4,
    "JIS G3106": 5,
    "LEGACY_CN": 50,
}

_LEGACY_PREFIXES = ("16MN", "Q345", "ST52")


def clean_grade_surface(raw_grade: str) -> str:
    """Normalize fullwidth chars, spacing, and standard prefix noise for key lookup."""
    text = unicodedata.normalize("NFKC", raw_grade).strip()
    text = re.sub(r"^(?:EN\s*10025|ASTM|GB/T\s*\d+)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", "", text)
    return text.upper()


class DisjointSetUnion:
    """Path-compressed Union-Find with deterministic lexical union tie-breaking."""

    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def add(self, item: str) -> str:
        """Ensure item exists in DSU and return its current root."""
        if item not in self._parent:
            self._parent[item] = item
        return self.find(item)

    def find(self, item: str) -> str:
        """Find root with iterative path compression."""
        if item not in self._parent:
            self._parent[item] = item
            return item
        root = item
        while self._parent[root] != root:
            root = self._parent[root]
        curr = item
        while curr != root:
            nxt = self._parent[curr]
            self._parent[curr] = root
            curr = nxt
        return root

    def union(self, a: str, b: str) -> None:
        """Merge equivalence sets containing a and b using lexical root ordering."""
        ra = self.find(a)
        rb = self.find(b)
        if ra == rb:
            return
        if ra <= rb:
            self._parent[rb] = ra
        else:
            self._parent[ra] = rb

    def components(self) -> list[tuple[str, ...]]:
        """Return deterministically sorted equivalence classes."""
        groups: dict[str, list[str]] = {}
        for node in sorted(self._parent):
            root = self.find(node)
            groups.setdefault(root, []).append(node)
        result = [tuple(sorted(members)) for members in groups.values()]
        result.sort(key=lambda grp: grp[0])
        return result


def _representative_sort_key(
    member_key: str,
    display_map: dict[str, str],
    meta_map: dict[str, BaseMetalMetadata],
    priority_map: dict[str, int],
) -> tuple[int, int, int, int, str]:
    display = display_map.get(member_key, member_key)
    meta = meta_map.get(member_key)
    if meta is not None:
        std_prio = priority_map.get(meta.standard, 40)
        legacy_flag = 1 if meta.is_legacy else 0
        has_meta = 0
    else:
        std_prio = 80
        legacy_flag = 1 if any(member_key.startswith(p) for p in _LEGACY_PREFIXES) else 0
        has_meta = 1
    z_penalty = 1 if "-Z" in member_key or "+N" in member_key or "G3" in member_key else 0
    return (has_meta, legacy_flag, std_prio, z_penalty, len(display), display)


def build_equivalence_classes(
    alias_pairs: Iterable[tuple[str, str]],
    metadata_records: Iterable[BaseMetalMetadata],
    standard_priority: dict[str, int] | None = None,
) -> tuple[dict[str, EquivalenceClass], dict[str, str], str]:
    """Merge alias pairs into order-invariant equivalence classes and elect representatives."""
    priority_map = dict(DEFAULT_STANDARD_PRIORITY)
    if standard_priority:
        priority_map.update(standard_priority)

    dsu = DisjointSetUnion()
    display_map: dict[str, str] = {}
    meta_map: dict[str, BaseMetalMetadata] = {}

    for rec in sorted(metadata_records, key=lambda r: clean_grade_surface(r.grade)):
        key = clean_grade_surface(rec.grade)
        dsu.add(key)
        display_map.setdefault(key, rec.grade)
        meta_map[key] = rec

    for left, right in alias_pairs:
        lk = clean_grade_surface(left)
        rk = clean_grade_surface(right)
        if not lk or not rk:
            continue
        display_map.setdefault(lk, left.strip())
        display_map.setdefault(rk, right.strip())
        dsu.union(lk, rk)

    classes_by_canonical: dict[str, EquivalenceClass] = {}
    lookup_to_canonical: dict[str, str] = {}
    fingerprint_items: list[tuple[str, list[str]]] = []

    for comp_keys in dsu.components():
        winner_key = min(
            comp_keys,
            key=lambda k: _representative_sort_key(k, display_map, meta_map, priority_map),
        )
        canonical_display = display_map.get(winner_key, winner_key)
        winner_meta = meta_map.get(winner_key)
        if winner_meta is None:
            for k in comp_keys:
                if k in meta_map:
                    winner_meta = meta_map[k]
                    break
        std_name = winner_meta.standard if winner_meta else "UNKNOWN"
        yield_mpa = winner_meta.yield_mpa if winner_meta else 345
        impact_temp = winner_meta.impact_temp_c if winner_meta else 0

        member_displays = tuple(sorted({display_map.get(k, k) for k in comp_keys}))
        eq_cls = EquivalenceClass(
            canonical_grade=canonical_display,
            standard=std_name,
            yield_mpa=yield_mpa,
            impact_temp_c=impact_temp,
            members=member_displays,
        )
        classes_by_canonical[canonical_display] = eq_cls
        for k in comp_keys:
            lookup_to_canonical[k] = canonical_display
        fingerprint_items.append((canonical_display, list(member_displays)))

    fingerprint_items.sort(key=lambda item: item[0])
    payload_str = "|".join(f"{canon}:{','.join(members)}" for canon, members in fingerprint_items)
    fingerprint = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()[:16]
    return classes_by_canonical, lookup_to_canonical, fingerprint
