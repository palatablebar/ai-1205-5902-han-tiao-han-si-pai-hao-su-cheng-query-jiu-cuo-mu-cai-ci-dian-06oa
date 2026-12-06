"""Data contracts for M3 filler_alias_graph."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FillerMetalSpec:
    """Standard welding consumable specification and hydrogen/impact profile."""

    code: str
    standard: str
    process: str
    coating: str
    hydrogen_class: str
    hydrogen_rank: int
    diffusible_hydrogen_ml: float
    min_tensile_mpa: int
    min_yield_mpa: int
    impact_kv2_by_temp: dict[str, float]
    aliases: tuple[str, ...] = field(default_factory=tuple)

    def kv2_at_temp(self, temp_c: int) -> float:
        """Interpolate or look up guaranteed Charpy V-notch KV2 energy at temp_c."""
        key = str(temp_c)
        if key in self.impact_kv2_by_temp:
            return float(self.impact_kv2_by_temp[key])
        points = sorted((int(k), float(v)) for k, v in self.impact_kv2_by_temp.items())
        if not points:
            return 0.0
        if temp_c <= points[0][0]:
            return points[0][1]
        if temp_c >= points[-1][0]:
            return points[-1][1]
        for idx in range(len(points) - 1):
            t0, e0 = points[idx]
            t1, e1 = points[idx + 1]
            if t0 <= temp_c <= t1:
                ratio = (temp_c - t0) / float(t1 - t0)
                return e0 + ratio * (e1 - e0)
        return points[-1][1]


@dataclass(frozen=True)
class BrokenCycleRecord:
    """Tarjan SCC collapse record showing cycle nodes and elected anchor."""

    scc_nodes: tuple[str, ...]
    anchor_node: str
    broken_back_edges: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class DowngradeBlockedEdge:
    """Trace entry when constrained beam search blocks low-H to acidic downgrade."""

    source_node: str
    target_node: str
    source_hydrogen_class: str
    target_hydrogen_class: str
    reason: str


@dataclass(frozen=True)
class RewriteCandidate:
    """Ranked filler metal rewrite candidate emitted by constrained beam search."""

    code: str
    spec: FillerMetalSpec
    path_nodes: tuple[str, ...]
    path_score: float
    lexical_similarity: float
    metallurgical_fit: float
    hop_count: int


@dataclass(frozen=True)
class RewriteGraphResult:
    """Complete rewrite graph output bound to active dictionary config_hash."""

    config_hash: str
    version_tag: str
    seed_terms: tuple[str, ...]
    canonical_metal: str
    scc_cycles_broken: tuple[BrokenCycleRecord, ...] = field(default_factory=tuple)
    blocked_downgrades: tuple[DowngradeBlockedEdge, ...] = field(default_factory=tuple)
    candidates: tuple[RewriteCandidate, ...] = field(default_factory=tuple)
    cache_hit: bool = False

    def to_dict(self) -> dict[str, object]:
        """Serialize rewrite graph result into JSON-compatible dict."""
        return {
            "config_hash": self.config_hash,
            "version_tag": self.version_tag,
            "seed_terms": list(self.seed_terms),
            "canonical_metal": self.canonical_metal,
            "cache_hit": self.cache_hit,
            "scc_cycles_broken": [
                {
                    "scc_nodes": list(c.scc_nodes),
                    "anchor_node": c.anchor_node,
                    "broken_back_edges": [list(e) for e in c.broken_back_edges],
                }
                for c in self.scc_cycles_broken
            ],
            "blocked_downgrades": [
                {
                    "source_node": b.source_node,
                    "target_node": b.target_node,
                    "source_hydrogen_class": b.source_hydrogen_class,
                    "target_hydrogen_class": b.target_hydrogen_class,
                    "reason": b.reason,
                }
                for b in self.blocked_downgrades
            ],
            "candidates": [
                {
                    "code": cand.code,
                    "standard": cand.spec.standard,
                    "hydrogen_class": cand.spec.hydrogen_class,
                    "diffusible_hydrogen_ml": cand.spec.diffusible_hydrogen_ml,
                    "path_nodes": list(cand.path_nodes),
                    "path_score": round(cand.path_score, 4),
                    "lexical_similarity": round(cand.lexical_similarity, 4),
                    "metallurgical_fit": round(cand.metallurgical_fit, 4),
                    "hop_count": cand.hop_count,
                }
                for cand in self.candidates
            ],
        }
