"""Public service facade for M1 electrode_code_lexer."""

from __future__ import annotations

from .code_tokenizer import build_nfkc_byte_span_map, scan_welding_tokens
from .contracts import LexerResult, TokenCategory


class ElectrodeLexerService:
    """Tokenizes welder queries and restores exact UTF-8 byte offsets."""

    def tokenize(self, raw_query: str) -> LexerResult:
        """Analyze raw welder query into typed tokens with verified byte offsets."""
        if not isinstance(raw_query, str):
            raise TypeError("raw_query must be a str")
        raw_bytes = raw_query.encode("utf-8")
        normalized, tokens, detected_temp_c, preheat_c, interpass_c, offsets_ok = scan_welding_tokens(raw_query)

        filler_hints: list[str] = []
        metal_hints: list[str] = []
        covered_norm_chars = 0

        for tok in tokens:
            covered_norm_chars += len(tok.normalized_text)
            if tok.category in {TokenCategory.FILLER_CODE, TokenCategory.WELDER_SHORTHAND}:
                if tok.canonical_hint not in filler_hints:
                    filler_hints.append(tok.canonical_hint)
            elif tok.category == TokenCategory.BASE_METAL:
                if tok.canonical_hint not in metal_hints:
                    metal_hints.append(tok.canonical_hint)

        non_ws_len = max(1, len("".join(normalized.split())))
        coverage = min(1.0, covered_norm_chars / non_ws_len)

        return LexerResult(
            raw_query=raw_query,
            raw_byte_length=len(raw_bytes),
            normalized_query=normalized,
            tokens=tuple(tokens),
            extracted_filler_hints=tuple(filler_hints),
            extracted_metal_hints=tuple(metal_hints),
            detected_temp_c=detected_temp_c,
            detected_preheat_temp_c=preheat_c,
            detected_interpass_temp_c=interpass_c,
            domain_token_coverage=coverage,
            byte_offsets_verified=offsets_ok,
        )

    def restore_span_text(self, raw_query: str, raw_byte_start: int, raw_byte_end: int) -> str:
        """Slice original UTF-8 text using byte offsets for downstream verification."""
        raw_bytes = raw_query.encode("utf-8")
        if raw_byte_start < 0 or raw_byte_end > len(raw_bytes) or raw_byte_start > raw_byte_end:
            raise ValueError(
                f"Invalid UTF-8 byte range [{raw_byte_start}, {raw_byte_end}) for length {len(raw_bytes)}"
            )
        return raw_bytes[raw_byte_start:raw_byte_end].decode("utf-8")

    def inspect_span_map(self, raw_query: str) -> list[dict[str, object]]:
        """Expose character-to-byte span diagnostics for edge-case debugging."""
        _, spans = build_nfkc_byte_span_map(raw_query)
        return [
            {
                "norm_char": s.norm_char,
                "raw_byte_start": s.raw_byte_start,
                "raw_byte_end": s.raw_byte_end,
                "raw_char_start": s.raw_char_start,
                "raw_char_end": s.raw_char_end,
            }
            for s in spans
        ]
