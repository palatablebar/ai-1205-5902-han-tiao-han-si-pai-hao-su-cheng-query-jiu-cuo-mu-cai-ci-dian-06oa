"""Public service facade for M3 filler_alias_graph."""

from __future__ import annotations

from typing import Any, Iterable

from welding_rod_query.base_metal_norm import (
    BaseMetalNormService,
    DissimilarJointNormalization,
    NormalizedBaseMetal,
)
from welding_rod_query.core import ConfigHashMismatchError, compute_config_hash, load_project_json
from welding_rod_query.electrode_code_lexer import ElectrodeLexerService, LexerResult

from .alias_rewriter import DirectedAliasEdge, condense_cycles_to_dag, constrained_beam_search
from .contracts import (
    BrokenCycleRecord,
    FillerMetalSpec,
    RewriteCandidate,
    RewriteGraphResult,
)

_JOINT_STRENGTH_TOLERANCE_MPA = 25


def joint_strength_floor(joint: DissimilarJointNormalization) -> float:
    """Minimum filler yield that equal-matches the high-strength joint side."""
    return float(joint.governing_yield_mpa - _JOINT_STRENGTH_TOLERANCE_MPA)


class FillerAliasGraphService:
    """Manages cycle-free alias graph rewriting and config_hash cache invalidation."""

    def __init__(
        self,
        initial_config_hash: str | None = None,
        initial_version_tag: str | None = None,
        beam_width: int | None = None,
        max_hops: int | None = None,
    ) -> None:
        defaults: dict[str, Any] = load_project_json("configs/welding_defaults.json")
        policies: dict[str, Any] = load_project_json("configs/welding_policies.json")
        catalog: dict[str, Any] = load_project_json("sample_data/filler_metal_catalog.json")

        self.beam_width = int(beam_width if beam_width is not None else defaults.get("beam_width", 4))
        self.max_hops = int(max_hops if max_hops is not None else defaults.get("max_rewrite_hops", 4))
        self._hydrogen_ranks = {
            str(k): int(v) for k, v in defaults.get("hydrogen_tier_ranks", {}).items()
        }

        self._specs: dict[str, FillerMetalSpec] = {}
        self._alias_to_spec: dict[str, FillerMetalSpec] = {}
        self._base_edges: list[DirectedAliasEdge] = []
        self._load_catalog(catalog)

        baseline_policy = dict(policies.get("baseline_policy", {}))
        self._version_tag = initial_version_tag or str(
            baseline_policy.get("version_tag", defaults.get("active_version", "base"))
        )
        self._active_config_hash = initial_config_hash or compute_config_hash(baseline_policy)
        self._extra_edges: list[DirectedAliasEdge] = []

        self._dag_adj: dict[str, list[DirectedAliasEdge]] = {}
        self._node_to_anchor: dict[str, str] = {}
        self._broken_cycles: list[BrokenCycleRecord] = []
        self._query_cache: dict[tuple[str, tuple[str, ...], str, bool], RewriteGraphResult] = {}
        self._rebuild_condensed_graph()

    def _load_catalog(self, catalog: dict[str, Any]) -> None:
        for entry in catalog.get("filler_metals", []):
            h_class = str(entry["hydrogen_class"])
            spec = FillerMetalSpec(
                code=str(entry["code"]),
                standard=str(entry["standard"]),
                process=str(entry["process"]),
                coating=str(entry["coating"]),
                hydrogen_class=h_class,
                hydrogen_rank=self._hydrogen_ranks.get(h_class, 0),
                diffusible_hydrogen_ml=float(entry["diffusible_hydrogen_ml"]),
                min_tensile_mpa=int(entry["min_tensile_mpa"]),
                min_yield_mpa=int(entry["min_yield_mpa"]),
                impact_kv2_by_temp={str(k): float(v) for k, v in entry["impact_kv2_by_temp"].items()},
                aliases=tuple(str(a) for a in entry.get("aliases", [])),
            )
            self._specs[spec.code] = spec
            self._alias_to_spec[spec.code] = spec
            for alias in spec.aliases:
                self._alias_to_spec[alias] = spec
                self._base_edges.append(
                    DirectedAliasEdge(source=alias, target=spec.code, weight=0.95, relation="catalog_alias")
                )

        for raw_edge in catalog.get("alias_directed_edges", []):
            src, dst, weight, rel = raw_edge
            self._base_edges.append(
                DirectedAliasEdge(source=str(src), target=str(dst), weight=float(weight), relation=str(rel))
            )

    def _rebuild_condensed_graph(self) -> None:
        all_edges = self._base_edges + self._extra_edges
        dag_adj, node_to_anchor, broken = condense_cycles_to_dag(all_edges, self._alias_to_spec)
        self._dag_adj = dag_adj
        self._node_to_anchor = node_to_anchor
        self._broken_cycles = broken
        self._query_cache.clear()

    @property
    def active_config_hash(self) -> str:
        """Return currently bound dictionary config_hash."""
        return self._active_config_hash

    @property
    def version_tag(self) -> str:
        """Return currently active dictionary version tag."""
        return self._version_tag

    @property
    def cache_size(self) -> int:
        """Return number of cached rewrite graph responses."""
        return len(self._query_cache)

    def list_specs(self) -> list[FillerMetalSpec]:
        """Return all registered standard filler metal specs."""
        return [self._specs[k] for k in sorted(self._specs)]

    def invalidate_on_config_change(
        self,
        new_config_hash: str,
        version_tag: str,
        extra_aliases: Iterable[tuple[str, str]] | None = None,
    ) -> dict[str, object]:
        """Invalidate rewrite cache and recompile alias DAG for new config_hash."""
        old_hash = self._active_config_hash
        evicted = len(self._query_cache)
        self._active_config_hash = new_config_hash
        self._version_tag = version_tag
        self._extra_edges = [
            DirectedAliasEdge(source=str(s), target=str(t), weight=0.97, relation="canary_alias")
            for s, t in (extra_aliases or ())
        ]
        self._rebuild_condensed_graph()
        return {
            "module": "filler_alias_graph",
            "old_config_hash": old_hash,
            "new_config_hash": new_config_hash,
            "version_tag": version_tag,
            "evicted_entries": evicted,
        }

    def rewrite_query(
        self,
        lexer_result: LexerResult,
        base_metal: NormalizedBaseMetal,
        expected_config_hash: str | None = None,
        service_temp_c: int | None = None,
        dissimilar_joint: DissimilarJointNormalization | None = None,
    ) -> RewriteGraphResult:
        """Expand filler hints across cycle-free DAG using safety-constrained beam search."""
        if expected_config_hash is not None and expected_config_hash != self._active_config_hash:
            raise ConfigHashMismatchError(
                expected_hash=expected_config_hash,
                actual_hash=self._active_config_hash,
                module_name="filler_alias_graph",
            )

        seeds = list(lexer_result.extracted_filler_hints)
        if not seeds and base_metal.matched:
            seeds = ["E7018"] if base_metal.yield_mpa < 440 else ["E8018-G"]

        require_low_hydrogen = bool(
            (base_metal.matched and base_metal.yield_mpa >= 355 and base_metal.default_impact_temp_c <= -20)
            or (dissimilar_joint is not None and dissimilar_joint.require_low_hydrogen)
            or (service_temp_c is not None and service_temp_c <= -20)
            or any(
                (self._alias_to_spec.get(s) and self._alias_to_spec[s].hydrogen_rank >= 2)
                for s in seeds
            )
        )

        joint_label = dissimilar_joint.joint_label if dissimilar_joint is not None else ""
        cache_key = (
            self._active_config_hash,
            tuple(seeds),
            base_metal.canonical_grade,
            joint_label,
            bool(require_low_hydrogen),
            service_temp_c,
        )
        cached = self._query_cache.get(cache_key)
        if cached is not None:
            return RewriteGraphResult(
                config_hash=cached.config_hash,
                version_tag=cached.version_tag,
                seed_terms=cached.seed_terms,
                canonical_metal=cached.canonical_metal,
                scc_cycles_broken=cached.scc_cycles_broken,
                blocked_downgrades=cached.blocked_downgrades,
                candidates=cached.candidates,
                cache_hit=True,
            )

        best_paths, blocked = constrained_beam_search(
            seeds=seeds,
            dag_adj=self._dag_adj,
            node_to_anchor=self._node_to_anchor,
            alias_to_spec=self._alias_to_spec,
            beam_width=self.beam_width,
            max_hops=self.max_hops,
            require_low_hydrogen=require_low_hydrogen,
        )

        # Ensure suitable joint-compliant fallbacks are ranked when the beam is narrow.
        # For dissimilar joints, equal-match targets the high-strength side while
        # strength inherited from the low-strength side must also be preserved.
        # Dissimilar joints always get an equal-match injection because the low-
        # strength side may only seed low-strength fillers.
        inject_fallback = len(best_paths) < 2 or dissimilar_joint is not None
        min_yield_target = (
            dissimilar_joint.governing_yield_mpa
            if dissimilar_joint is not None
            else base_metal.yield_mpa
        )
        if base_metal.matched and inject_fallback:
            for spec in self._specs.values():
                if spec.code in best_paths:
                    continue
                if require_low_hydrogen and spec.hydrogen_rank == 0:
                    continue
                if spec.min_yield_mpa >= min_yield_target - 20:
                    best_paths[spec.code] = ((spec.code,), 0.62, 0)

        candidates: list[RewriteCandidate] = []
        for code, (path_nodes, path_score, hops) in best_paths.items():
            spec = self._specs[code]
            lex_sim = min(1.0, path_score)
            if dissimilar_joint is not None:
                met_fit = self._dissimilar_metallurgical_fit(spec, dissimilar_joint)
            else:
                met_fit = self._single_metal_metallurgical_fit(spec, base_metal)
            candidates.append(
                RewriteCandidate(
                    code=code,
                    spec=spec,
                    path_nodes=path_nodes,
                    path_score=path_score,
                    lexical_similarity=lex_sim,
                    metallurgical_fit=met_fit,
                    hop_count=hops,
                )
            )

        candidates.sort(
            key=lambda c: (-c.path_score, -c.metallurgical_fit, c.code)
        )
        result = RewriteGraphResult(
            config_hash=self._active_config_hash,
            version_tag=self._version_tag,
            seed_terms=tuple(seeds),
            canonical_metal=base_metal.canonical_grade,
            scc_cycles_broken=tuple(self._broken_cycles),
            blocked_downgrades=tuple(blocked),
            candidates=tuple(candidates),
            cache_hit=False,
        )
        self._query_cache[cache_key] = result
        return result

    @staticmethod
    def _single_metal_metallurgical_fit(
        spec: FillerMetalSpec,
        base_metal: NormalizedBaseMetal,
    ) -> float:
        """Score filler fit against a single base-metal yield target."""
        yield_gap = spec.min_yield_mpa - base_metal.yield_mpa
        if yield_gap >= 0:
            return max(0.5, 1.0 - min(0.4, yield_gap / 300.0))
        return max(0.1, 0.7 + yield_gap / 200.0)

    @staticmethod
    def _dissimilar_metallurgical_fit(
        spec: FillerMetalSpec,
        joint: DissimilarJointNormalization,
    ) -> float:
        """Score filler fit against both sides of a dissimilar joint.

        Equal-match strength targets the high-strength side but an excessive
        over-match (beyond a safe cap) raises cold-crack risk on the low side,
        so the score decays once the over-match exceeds the joint mismatch.
        """
        high_yield = joint.governing_yield_mpa
        low_yield = min(joint.side_a.yield_mpa, joint.side_b.yield_mpa)
        yield_gap = spec.min_yield_mpa - high_yield
        if yield_gap >= 0:
            overmatch = spec.min_yield_mpa - high_yield
            safe_cap = max(60, joint.strength_mismatch_mpa)
            penalty = min(0.35, max(0.0, overmatch - safe_cap) / 400.0)
            return max(0.5, 1.0 - min(0.4, overmatch / 300.0) - penalty)
        # Undermatching the high side is penalized by how far below it falls,
        # and is never allowed to drop below the low side's own strength band.
        under = high_yield - spec.min_yield_mpa
        if spec.min_yield_mpa < low_yield:
            return max(0.1, 0.6 - under / 400.0)
        return max(0.1, 0.7 - under / 300.0)

    def rewrite_text_direct(
        self,
        raw_query: str,
        base_metal_raw: str = "",
        expected_config_hash: str | None = None,
    ) -> RewriteGraphResult:
        """Convenience entrypoint executing M1+M2+M3 for standalone graph inspection."""
        lexer = ElectrodeLexerService()
        metal_norm = BaseMetalNormService()
        lex_res = lexer.tokenize(raw_query)
        target_metal = base_metal_raw or (lex_res.extracted_metal_hints[0] if lex_res.extracted_metal_hints else "")
        metal_res = metal_norm.normalize(target_metal)
        return self.rewrite_query(lex_res, metal_res, expected_config_hash=expected_config_hash)
