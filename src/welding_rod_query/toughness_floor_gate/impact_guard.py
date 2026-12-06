"""Impact energy interpolation and hydrogen ceiling verification logic."""

from __future__ import annotations

import hashlib
from typing import Iterable

from welding_rod_query.base_metal_norm import NormalizedBaseMetal
from welding_rod_query.filler_alias_graph import FillerMetalSpec

from .contracts import (
    PassedFillerEvaluation,
    ToughnessBlockTicket,
    ToughnessPolicyProfile,
)


def resolve_required_thresholds(
    profile: ToughnessPolicyProfile,
    base_metal: NormalizedBaseMetal,
    service_temp_c: int,
) -> tuple[float, float, bool]:
    """Compute effective KV2 floor (J), max diffusible [H] (mL/100g), and low-H flag."""
    temp_points = sorted(profile.temperature_c_floors.items())
    base_temp_floor = 34.0
    if temp_points:
        if service_temp_c <= temp_points[0][0]:
            base_temp_floor = temp_points[0][1]
        else:
            matched_floor = temp_points[-1][1]
            for t_key, floor_j in temp_points:
                if service_temp_c <= t_key:
                    matched_floor = floor_j
                    break
            base_temp_floor = matched_floor

    grade_rule = profile.grade_overrides.get(base_metal.canonical_grade, {})
    grade_kv2 = float(grade_rule.get("min_kv2_joules", 27.0))
    required_kv2 = max(base_temp_floor, grade_kv2) + profile.strict_kv2_margin_joules

    raw_h_cap = float(grade_rule.get("max_hydrogen_ml", profile.default_max_hydrogen_ml))
    if service_temp_c <= -40:
        raw_h_cap = min(raw_h_cap, 4.5)
    elif service_temp_c <= -20:
        raw_h_cap = min(raw_h_cap, 5.0)
    max_hydrogen = max(2.0, raw_h_cap - profile.strict_hydrogen_margin_ml)

    require_low_h = bool(grade_rule.get("require_low_hydrogen", service_temp_c <= -20))
    return required_kv2, max_hydrogen, require_low_h


def evaluate_filler_candidates(
    specs: Iterable[FillerMetalSpec],
    profile: ToughnessPolicyProfile,
    base_metal: NormalizedBaseMetal,
    service_temp_c: int,
) -> tuple[list[PassedFillerEvaluation], list[ToughnessBlockTicket], float, float]:
    """Screen each candidate filler metal and emit block tickets for non-compliant items."""
    required_kv2, max_hydrogen, require_low_h = resolve_required_thresholds(
        profile=profile,
        base_metal=base_metal,
        service_temp_c=service_temp_c,
    )

    passed: list[PassedFillerEvaluation] = []
    blocked: list[ToughnessBlockTicket] = []

    for spec in specs:
        actual_kv2 = spec.kv2_at_temp(service_temp_c)
        actual_h = float(spec.diffusible_hydrogen_ml)
        violations: list[str] = []

        kv2_shortfall = max(0.0, required_kv2 - actual_kv2)
        if kv2_shortfall > 1e-9:
            violations.append("LOW_KV2_IMPACT_ENERGY")

        h_excess = max(0.0, actual_h - max_hydrogen)
        if h_excess > 1e-9:
            violations.append("EXCESS_DIFFUSIBLE_HYDROGEN")

        if require_low_h and spec.hydrogen_rank == 0:
            violations.append("NON_LOW_HYDROGEN_COATING")

        if base_metal.matched and spec.min_yield_mpa < base_metal.yield_mpa - 25:
            violations.append("UNDERMATCHED_YIELD_STRENGTH")

        if violations:
            digest = hashlib.sha256(
                f"{profile.config_hash}:{base_metal.canonical_grade}:{service_temp_c}:{spec.code}".encode("utf-8")
            ).hexdigest()[:8]
            blocked.append(
                ToughnessBlockTicket(
                    ticket_id=f"BLK-{digest.upper()}",
                    filler_code=spec.code,
                    canonical_grade=base_metal.canonical_grade,
                    service_temp_c=service_temp_c,
                    actual_kv2_joules=actual_kv2,
                    required_kv2_joules=required_kv2,
                    kv2_shortfall_joules=kv2_shortfall,
                    actual_hydrogen_ml=actual_h,
                    max_hydrogen_ml=max_hydrogen,
                    hydrogen_excess_ml=h_excess,
                    violation_codes=tuple(violations),
                    config_hash=profile.config_hash,
                    version_tag=profile.version_tag,
                )
            )
            continue

        kv2_margin = actual_kv2 - required_kv2
        h_margin = max_hydrogen - actual_h
        margin_ratio = min(
            2.0,
            (kv2_margin / max(1.0, required_kv2)) + (h_margin / max(1.0, max_hydrogen)),
        )
        passed.append(
            PassedFillerEvaluation(
                filler_code=spec.code,
                actual_kv2_joules=actual_kv2,
                required_kv2_joules=required_kv2,
                kv2_margin_joules=kv2_margin,
                actual_hydrogen_ml=actual_h,
                max_hydrogen_ml=max_hydrogen,
                hydrogen_margin_ml=h_margin,
                margin_ratio=margin_ratio,
            )
        )

    passed.sort(key=lambda item: (-item.margin_ratio, item.filler_code))
    return passed, blocked, required_kv2, max_hydrogen
