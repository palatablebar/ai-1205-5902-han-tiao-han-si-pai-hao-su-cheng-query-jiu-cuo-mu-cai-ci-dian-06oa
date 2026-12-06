"""Stable LogSumExp, high-precision Decimal softmax, and Helmholtz OOD scoring."""

from __future__ import annotations

import math
from decimal import Decimal, localcontext
from typing import Sequence


def _validate_logits(logits: Sequence[float], temperature: float) -> list[float]:
    if temperature <= 0.0 or not math.isfinite(temperature):
        raise ValueError(f"temperature must be finite and > 0, got {temperature}")
    if not logits:
        raise ValueError("logits sequence must not be empty")
    values = [float(x) for x in logits]
    for idx, val in enumerate(values):
        if not math.isfinite(val):
            raise ValueError(f"logit at index {idx} is non-finite: {val}")
    return values


def stable_logsumexp(logits: Sequence[float], temperature: float = 1.0) -> float:
    """Compute log(sum(exp(x / T))) using max-shift to avoid +/-500 overflow/underflow."""
    values = _validate_logits(logits, temperature)
    scaled = [x / temperature for x in values]
    max_val = max(scaled)
    acc = 0.0
    for item in scaled:
        acc += math.exp(item - max_val)
    return max_val + math.log(acc)


def stable_softmax(logits: Sequence[float], temperature: float = 1.0) -> list[float]:
    """Compute numerically stable softmax probabilities across extreme logits."""
    values = _validate_logits(logits, temperature)
    scaled = [x / temperature for x in values]
    max_val = max(scaled)
    exps = [math.exp(item - max_val) for item in scaled]
    denom = sum(exps)
    if denom <= 0.0 or not math.isfinite(denom):
        raise ArithmeticError("Softmax denominator collapsed to non-positive or non-finite")
    return [val / denom for val in exps]


def decimal_softmax_reference(
    logits: Sequence[float],
    temperature: float = 1.0,
    precision: int = 64,
) -> list[Decimal]:
    """High-precision Decimal softmax reference for verifying float64 error < 1e-6."""
    values = _validate_logits(logits, temperature)
    with localcontext() as ctx:
        ctx.prec = precision
        dec_temp = Decimal(str(temperature))
        scaled = [Decimal(str(x)) / dec_temp for x in values]
        max_val = max(scaled)
        exps = [(item - max_val).exp() for item in scaled]
        denom = sum(exps)
        return [val / denom for val in exps]


def max_softmax_decimal_error(logits: Sequence[float], temperature: float = 1.0) -> float:
    """Measure maximum absolute deviation between float64 stable softmax and Decimal reference."""
    probs_f64 = stable_softmax(logits, temperature=temperature)
    probs_dec = decimal_softmax_reference(logits, temperature=temperature)
    return max(abs(pf - float(pd)) for pf, pd in zip(probs_f64, probs_dec))


def compute_free_energy(logits: Sequence[float], temperature: float = 1.25) -> float:
    """Compute Helmholtz free energy E(x; T) = -T * LogSumExp(logits / T) for OOD detection."""
    lse = stable_logsumexp(logits, temperature=temperature)
    return -temperature * lse


def compute_shannon_entropy(probabilities: Sequence[float]) -> float:
    """Compute predictive Shannon entropy in nats."""
    entropy = 0.0
    for p in probabilities:
        if p > 1e-15:
            entropy -= p * math.log(p)
    return entropy


def build_domain_logits(
    lexical_scores: Sequence[float],
    metallurgical_fits: Sequence[float],
    toughness_margins: Sequence[float],
    domain_token_coverage: float,
    has_base_metal_match: bool,
) -> list[float]:
    """Synthesize calibrated pre-softmax logits reflecting welding domain evidence."""
    if not lexical_scores:
        return [-1.8, -2.1]
    logits: list[float] = []
    evidence_bias = 3.2 * domain_token_coverage + (1.6 if has_base_metal_match else -1.8)
    for lex, fit, margin in zip(lexical_scores, metallurgical_fits, toughness_margins):
        raw = evidence_bias + 2.8 * lex + 2.2 * fit + 0.9 * max(-1.0, min(2.0, margin))
        logits.append(raw)
    return logits
