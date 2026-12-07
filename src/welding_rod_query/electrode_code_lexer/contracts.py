"""Data contracts for M1 electrode_code_lexer."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class TokenCategory(str, Enum):
    """Semantic token classes extracted from welder search queries."""

    FILLER_CODE = "FILLER_CODE"
    BASE_METAL = "BASE_METAL"
    WELDER_SHORTHAND = "WELDER_SHORTHAND"
    COATING_HINT = "COATING_HINT"
    TEMPERATURE_HINT = "TEMPERATURE_HINT"
    PREHEAT_TEMP = "PREHEAT_TEMP"
    INTERPASS_TEMP = "INTERPASS_TEMP"
    PROCESS_HINT = "PROCESS_HINT"


@dataclass(frozen=True)
class ByteCharSpan:
    """Mapping entry from one NFKC-normalized char back to original UTF-8 byte span."""

    norm_char: str
    raw_byte_start: int
    raw_byte_end: int
    raw_char_start: int
    raw_char_end: int


@dataclass(frozen=True)
class ElectrodeToken:
    """Recognized welding token with restored UTF-8 byte and char offsets."""

    token_id: str
    category: TokenCategory
    normalized_text: str
    canonical_hint: str
    raw_slice: str
    raw_byte_start: int
    raw_byte_end: int
    raw_char_start: int
    raw_char_end: int
    confidence: float


@dataclass(frozen=True)
class LexerResult:
    """Complete tokenization output for a single raw welder query."""

    raw_query: str
    raw_byte_length: int
    normalized_query: str
    tokens: tuple[ElectrodeToken, ...] = field(default_factory=tuple)
    extracted_filler_hints: tuple[str, ...] = field(default_factory=tuple)
    extracted_metal_hints: tuple[str, ...] = field(default_factory=tuple)
    detected_temp_c: int | None = None
    detected_preheat_temp_c: int | None = None
    detected_interpass_temp_c: int | None = None
    domain_token_coverage: float = 0.0
    byte_offsets_verified: bool = True

    def thermal_conditions(self) -> dict[str, int | None]:
        """Return order-independent thermal condition snapshot of the query."""
        return {
            "service_temp_c": self.detected_temp_c,
            "preheat_temp_c": self.detected_preheat_temp_c,
            "interpass_temp_c": self.detected_interpass_temp_c,
        }

    def to_dict(self) -> dict[str, object]:
        """Serialize lexer output to JSON-compatible dictionary."""
        return {
            "raw_query": self.raw_query,
            "raw_byte_length": self.raw_byte_length,
            "normalized_query": self.normalized_query,
            "detected_temp_c": self.detected_temp_c,
            "detected_preheat_temp_c": self.detected_preheat_temp_c,
            "detected_interpass_temp_c": self.detected_interpass_temp_c,
            "thermal_conditions": self.thermal_conditions(),
            "domain_token_coverage": round(self.domain_token_coverage, 4),
            "byte_offsets_verified": self.byte_offsets_verified,
            "extracted_filler_hints": list(self.extracted_filler_hints),
            "extracted_metal_hints": list(self.extracted_metal_hints),
            "tokens": [
                {
                    "token_id": tok.token_id,
                    "category": tok.category.value,
                    "normalized_text": tok.normalized_text,
                    "canonical_hint": tok.canonical_hint,
                    "raw_slice": tok.raw_slice,
                    "raw_byte_start": tok.raw_byte_start,
                    "raw_byte_end": tok.raw_byte_end,
                    "raw_char_start": tok.raw_char_start,
                    "raw_char_end": tok.raw_char_end,
                    "confidence": tok.confidence,
                }
                for tok in self.tokens
            ],
        }
