"""M2: Base metal grade equivalence-class merging and order-invariant normalization."""

from .contracts import (
    BaseMetalMetadata,
    DissimilarJointNormalization,
    EquivalenceClass,
    NormalizedBaseMetal,
)
from .service import BaseMetalNormService

__all__ = [
    "BaseMetalMetadata",
    "BaseMetalNormService",
    "DissimilarJointNormalization",
    "EquivalenceClass",
    "NormalizedBaseMetal",
]
