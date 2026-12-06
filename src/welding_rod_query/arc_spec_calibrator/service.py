"""Public service facade for M5 arc_spec_calibrator."""

from __future__ import annotations

from typing import Sequence

from welding_rod_query.core import load_project_json

from .arc_scorer import (
    build_domain_logits,
    compute_free_energy,
    compute_shannon_entropy,
    max_softmax_decimal_error,
    stable_logsumexp,
    stable_softmax,
)
from .contracts import (
    CalibratedCandidate,
    CalibrationDecision,
    CalibrationReport,
    CandidateFeatureVector,
)


class ArcSpecCalibratorService:
    """Calibrates candidate electrode logits and enforces free-energy OOD rejection."""

    def __init__(
        self,
        temperature: float | None = None,
        ood_energy_threshold: float | None = None,
    ) -> None:
        defaults = load_project_json("configs/welding_defaults.json")
        self.temperature = float(
            temperature if temperature is not None else defaults.get("temperature_calibration", 1.25)
        )
        self.ood_energy_threshold = float(
            ood_energy_threshold
            if ood_energy_threshold is not None
            else defaults.get("ood_energy_threshold", -3.15)
        )

    def calibrate_raw_logits(
        self,
        codes: Sequence[str],
        logits: Sequence[float],
        temperature: float | None = None,
        domain_signal_present: bool = True,
    ) -> CalibrationReport:
        """Calibrate explicit logits with Decimal verification and OOD energy gate."""
        if len(codes) != len(logits):
            raise ValueError("codes and logits must have equal length")
        temp = float(temperature if temperature is not None else self.temperature)
        lse = stable_logsumexp(logits, temperature=temp)
        probs = stable_softmax(logits, temperature=temp)
        max_err = max_softmax_decimal_error(logits, temperature=temp)
        free_energy = compute_free_energy(logits, temperature=temp)
        entropy = compute_shannon_entropy(probs)

        is_ood = (free_energy > self.ood_energy_threshold) or (not domain_signal_present)
        if is_ood:
            decision = CalibrationDecision.REJECT_OOD
            reason = (
                f"Free energy {free_energy:.3f} exceeds threshold {self.ood_energy_threshold:.3f} "
                f"(domain_signal={domain_signal_present})"
            )
        elif max(probs) < 0.38:
            decision = CalibrationDecision.LOW_CONFIDENCE_REVIEW
            reason = f"Top probability {max(probs):.3f} below 0.38 review floor"
        else:
            decision = CalibrationDecision.ACCEPT
            reason = ""

        candidates = tuple(
            sorted(
                (
                    CalibratedCandidate(
                        code=code,
                        raw_logit=float(logit),
                        probability=prob,
                        decimal_delta=max_err,
                    )
                    for code, logit, prob in zip(codes, logits, probs)
                ),
                key=lambda item: (-item.probability, item.code),
            )
        )

        return CalibrationReport(
            decision=decision,
            is_ood=is_ood,
            free_energy=free_energy,
            energy_threshold=self.ood_energy_threshold,
            temperature=temp,
            logsumexp_value=lse,
            max_decimal_error=max_err,
            entropy=entropy,
            candidates=candidates,
            rejection_reason=reason,
        )

    def calibrate_candidates(
        self,
        features: Sequence[CandidateFeatureVector],
        domain_token_coverage: float,
        has_base_metal_match: bool,
        override_logits: Sequence[float] | None = None,
    ) -> CalibrationReport:
        """Score candidate filler metals or reject non-welding queries via free energy."""
        if override_logits is not None:
            codes = [f.code for f in features] if features else [f"slot_{i}" for i in range(len(override_logits))]
            if len(codes) != len(override_logits):
                codes = [f"cand_{i + 1}" for i in range(len(override_logits))]
            return self.calibrate_raw_logits(
                codes=codes,
                logits=override_logits,
                domain_signal_present=(domain_token_coverage > 0.0 or has_base_metal_match or len(override_logits) > 0),
            )

        if not features or (domain_token_coverage <= 0.0 and not has_base_metal_match):
            ood_logits = [-1.4, -1.8, -2.2]
            return self.calibrate_raw_logits(
                codes=["OOD_NULL_1", "OOD_NULL_2", "OOD_NULL_3"],
                logits=ood_logits,
                domain_signal_present=False,
            )

        logits = build_domain_logits(
            lexical_scores=[f.lexical_similarity for f in features],
            metallurgical_fits=[f.metallurgical_fit for f in features],
            toughness_margins=[f.toughness_margin_ratio for f in features],
            domain_token_coverage=domain_token_coverage,
            has_base_metal_match=has_base_metal_match,
        )
        return self.calibrate_raw_logits(
            codes=[f.code for f in features],
            logits=logits,
            domain_signal_present=(domain_token_coverage > 0.0 or has_base_metal_match),
        )
