"""Tarjan SCC condensation and constrained beam search for filler aliases."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .contracts import BrokenCycleRecord, DowngradeBlockedEdge, FillerMetalSpec


@dataclass(frozen=True)
class DirectedAliasEdge:
    """Weighted directed rewrite edge in the filler-metal alias graph."""

    source: str
    target: str
    weight: float
    relation: str


def tarjan_scc(adjacency: dict[str, list[DirectedAliasEdge]]) -> list[tuple[str, ...]]:
    """Compute strongly connected components using Tarjan's DFS algorithm."""
    all_nodes = sorted(set(adjacency.keys()) | {e.target for edges in adjacency.values() for e in edges})
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[tuple[str, ...]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for edge in sorted(adjacency.get(node, ()), key=lambda e: e.target):
            nxt = edge.target
            if nxt not in indices:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], indices[nxt])

        if lowlink[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            sccs.append(tuple(sorted(component)))

    for node in all_nodes:
        if node not in indices:
            strongconnect(node)
    return sccs


def condense_cycles_to_dag(
    edges: Iterable[DirectedAliasEdge],
    alias_to_spec: dict[str, FillerMetalSpec],
) -> tuple[dict[str, list[DirectedAliasEdge]], dict[str, str], list[BrokenCycleRecord]]:
    """Collapse Tarjan SCC cycles into deterministic anchor nodes and acyclic DAG."""
    raw_adj: dict[str, list[DirectedAliasEdge]] = {}
    for edge in edges:
        raw_adj.setdefault(edge.source, []).append(edge)
        raw_adj.setdefault(edge.target, [])

    sccs = tarjan_scc(raw_adj)
    node_to_anchor: dict[str, str] = {}
    broken_records: list[BrokenCycleRecord] = []

    for scc in sccs:
        if len(scc) == 1:
            node = scc[0]
            has_self_loop = any(e.target == node for e in raw_adj.get(node, ()))
            node_to_anchor[node] = node
            if has_self_loop:
                broken_records.append(
                    BrokenCycleRecord(
                        scc_nodes=scc,
                        anchor_node=node,
                        broken_back_edges=((node, node),),
                    )
                )
            continue

        def anchor_rank(node_name: str) -> tuple[int, int, int, str]:
            spec = alias_to_spec.get(node_name)
            is_primary = 0 if (spec is not None and spec.code == node_name) else 1
            h_rank = -(spec.hydrogen_rank if spec is not None else -1)
            return (is_primary, h_rank, len(node_name), node_name)

        anchor = min(scc, key=anchor_rank)
        scc_set = set(scc)
        back_edges: list[tuple[str, str]] = []
        for u in scc:
            node_to_anchor[u] = anchor
            for e in raw_adj.get(u, ()):
                if e.target in scc_set:
                    back_edges.append((u, e.target))
        broken_records.append(
            BrokenCycleRecord(
                scc_nodes=scc,
                anchor_node=anchor,
                broken_back_edges=tuple(sorted(back_edges)),
            )
        )

    dag_adj: dict[str, list[DirectedAliasEdge]] = {}
    seen_pairs: dict[tuple[str, str], DirectedAliasEdge] = {}

    for edge in edges:
        src_anchor = node_to_anchor.get(edge.source, edge.source)
        dst_anchor = node_to_anchor.get(edge.target, edge.target)
        if src_anchor == dst_anchor:
            continue
        pair = (src_anchor, dst_anchor)
        prev = seen_pairs.get(pair)
        if prev is None or edge.weight > prev.weight:
            seen_pairs[pair] = DirectedAliasEdge(
                source=src_anchor,
                target=dst_anchor,
                weight=edge.weight,
                relation=edge.relation,
            )

    for pair, edge in sorted(seen_pairs.items()):
        dag_adj.setdefault(pair[0], []).append(edge)
        dag_adj.setdefault(pair[1], [])

    return dag_adj, node_to_anchor, broken_records


def is_substitution_admissible(
    source_spec: FillerMetalSpec | None,
    target_spec: FillerMetalSpec | None,
    require_low_hydrogen: bool,
) -> tuple[bool, str]:
    """Prevent unsafe low-hydrogen to acidic/cellulosic downgrade substitution."""
    if target_spec is None:
        return True, ""

    if require_low_hydrogen and target_spec.hydrogen_rank == 0:
        return (
            False,
            f"Base metal policy requires low-hydrogen filler; blocked acidic/cellulosic {target_spec.code}",
        )

    if source_spec is not None and source_spec.hydrogen_rank >= 2:
        if target_spec.hydrogen_rank == 0:
            return (
                False,
                f"Forbidden low-hydrogen ({source_spec.hydrogen_class}) -> acidic ({target_spec.hydrogen_class}) downgrade",
            )
        if target_spec.hydrogen_rank < source_spec.hydrogen_rank - 1:
            return (
                False,
                f"Hydrogen tier drop too large ({source_spec.hydrogen_class} -> {target_spec.hydrogen_class})",
            )

    return True, ""


def constrained_beam_search(
    seeds: Iterable[str],
    dag_adj: dict[str, list[DirectedAliasEdge]],
    node_to_anchor: dict[str, str],
    alias_to_spec: dict[str, FillerMetalSpec],
    beam_width: int,
    max_hops: int,
    require_low_hydrogen: bool,
) -> tuple[dict[str, tuple[tuple[str, ...], float, int]], list[DowngradeBlockedEdge]]:
    """Run safety-constrained beam search over condensed alias DAG."""
    best_by_spec_code: dict[str, tuple[tuple[str, ...], float, int]] = {}
    blocked: list[DowngradeBlockedEdge] = []
    blocked_keys: set[tuple[str, str]] = set()

    beam: list[tuple[str, tuple[str, ...], float, int, FillerMetalSpec | None]] = []
    for raw_seed in seeds:
        anchor = node_to_anchor.get(raw_seed, raw_seed)
        seed_spec = alias_to_spec.get(raw_seed) or alias_to_spec.get(anchor)
        beam.append((anchor, (raw_seed,) if raw_seed == anchor else (raw_seed, anchor), 1.0, 0, seed_spec))
        if seed_spec is not None:
            if not (require_low_hydrogen and seed_spec.hydrogen_rank == 0):
                prev = best_by_spec_code.get(seed_spec.code)
                if prev is None or 1.0 > prev[1]:
                    best_by_spec_code[seed_spec.code] = ((raw_seed,), 1.0, 0)
            else:
                bkey = (raw_seed, seed_spec.code)
                if bkey not in blocked_keys:
                    blocked_keys.add(bkey)
                    blocked.append(
                        DowngradeBlockedEdge(
                            source_node=raw_seed,
                            target_node=seed_spec.code,
                            source_hydrogen_class="BASE_METAL_REQ",
                            target_hydrogen_class=seed_spec.hydrogen_class,
                            reason=f"Blocked non-low-hydrogen seed {seed_spec.code} under low-hydrogen base metal rule",
                        )
                    )

    for _hop in range(max_hops):
        if not beam:
            break
        next_states: list[tuple[str, tuple[str, ...], float, int, FillerMetalSpec | None]] = []
        for node, path, score, hops, origin_spec in beam:
            src_spec = origin_spec or alias_to_spec.get(node)
            for edge in dag_adj.get(node, ()):
                if edge.target in path:
                    continue
                dst_spec = alias_to_spec.get(edge.target)
                allowed, reason = is_substitution_admissible(
                    src_spec, dst_spec, require_low_hydrogen=require_low_hydrogen
                )
                if not allowed:
                    bkey = (edge.source, edge.target)
                    if bkey not in blocked_keys:
                        blocked_keys.add(bkey)
                        blocked.append(
                            DowngradeBlockedEdge(
                                source_node=edge.source,
                                target_node=edge.target,
                                source_hydrogen_class=src_spec.hydrogen_class if src_spec else "UNKNOWN",
                                target_hydrogen_class=dst_spec.hydrogen_class if dst_spec else "UNKNOWN",
                                reason=reason,
                            )
                        )
                    continue

                new_score = score * edge.weight
                new_path = path + (edge.target,)
                new_hops = hops + 1
                effective_spec = dst_spec or src_spec
                next_states.append((edge.target, new_path, new_score, new_hops, effective_spec))
                if dst_spec is not None:
                    prev = best_by_spec_code.get(dst_spec.code)
                    if prev is None or new_score > prev[1]:
                        best_by_spec_code[dst_spec.code] = (new_path, new_score, new_hops)

        next_states.sort(key=lambda st: (-st[2], st[3], st[0]))
        beam = next_states[:beam_width]

    return best_by_spec_code, blocked
