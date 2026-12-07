"""NFKC byte-span mapping and regex-automaton lexer for welding queries."""

from __future__ import annotations

import re
import unicodedata

from .contracts import ByteCharSpan, ElectrodeToken, TokenCategory

_ZERO_WIDTH_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\ufe0e", "\ufe0f", "\u2060"})

SHORTHAND_CANONICAL_MAP: dict[str, str] = {
    "507焊条": "J507",
    "结507": "J507",
    "507": "J507",
    "507RH": "J507RH",
    "超低氢507": "J507RH",
    "耐寒507": "J507RH",
    "422焊条": "J422",
    "结422": "J422",
    "422": "J422",
    "7018": "E7018",
    "7018-1": "E7018-1",
    "耐低温7018": "E7018-1",
    "极地7018": "E7018-1",
    "7018低氢钾": "E7018",
    "低氢铁粉506": "E7018",
    "二保实芯丝": "ER50-6",
    "二保丝": "ER50-6",
    "70S-6": "ER70S-6",
    "SG2": "ER50-6",
    "G3Si1": "ER50-6",
    "药芯二保丝": "E71T-1C",
    "71T-1C": "E71T-1C",
    "71T-9CJ": "E71T-9C-J",
    "低温药芯丝": "E71T-9C-J",
    "YJ507Ni": "E71T-9C-J",
    "YJ502": "E71T-1C",
    "460高强低氢条": "E8018-G",
    "8018G": "E8018-G",
    "结607RH": "J607RH",
    "结557": "J557",
    "普通酸性焊条": "E4303",
    "纤维素下向焊条": "E6010",
    "6010": "E6010",
    "6013": "E6013",
}

_LEX_RULES: tuple[tuple[TokenCategory, re.Pattern[str], float], ...] = (
    (
        TokenCategory.FILLER_CODE,
        re.compile(
            r"(?i)(?:AWS\s+)?(?:"
            r"ER\d{2,3}[A-Z]?-[A-Z0-9-]+"
            r"|E\d{2,3}T-\d+[A-Z0-9-]*"
            r"|E\d{4}(?:-[A-Z0-9]+)?"
            r"|J\d{3}(?:RH|Fe|[A-Z])?"
            r"|THJ\d{3}[A-Z0-9]*|CHE\d{3}[A-Z0-9]*"
            r"|YJ\d{3}[A-Z0-9]*"
            r")"
        ),
        0.98,
    ),
    (
        TokenCategory.BASE_METAL,
        re.compile(
            r"(?:"
            r"Q\d{3}(?:q?[A-E]|N[D-E])?(?:-Z\d{2})?"
            r"|16Mn[D-E]?"
            r"|S\d{3}[JK][24](?:\+N|G3)?"
            r"|St52-3"
            r"|A572\s*Gr\d+|Gr\d+"
            r")"
        ),
        0.96,
    ),
    (
        TokenCategory.WELDER_SHORTHAND,
        re.compile(
            r"(?:"
            r"460高强低氢条|纤维素下向焊条|普通酸性焊条|低氢铁粉506|7018低氢钾"
            r"|二保实芯丝|药芯二保丝|超低氢507|耐低温7018|低温药芯丝|极地7018|耐寒507"
            r"|结507|结422|结557|结607RH|507焊条|422焊条|二保丝"
            r"|(?<![A-Za-z0-9-])(?:7018-1|7018|7016|70S-6|8018G|71T-1C|71T-9CJ|507RH|507|422|6010|6013|SG2|G3Si1)(?![A-Za-z0-9.])"
            r")"
        ),
        0.92,
    ),
    (
        TokenCategory.PREHEAT_TEMP,
        re.compile(
            r"(?:"
            r"(?:预热温度|预热至|预热)\s*[:：]?\s*(?:不低于|不小于|至少|不低于于|≥|>)?\s*(-?\d{1,3})\s*(?:℃|°C|度|[Cc](?![A-Za-z]))"
            r"|(-?\d{1,3})\s*(?:℃|°C|度)(?:预热|预热温度)"
            r")"
        ),
        0.94,
    ),
    (
        TokenCategory.INTERPASS_TEMP,
        re.compile(
            r"(?:"
            r"(?:道间温度|层间温度|道间|层间)\s*[:：]?\s*(?:不高于|不大于|最高|≤|<)?\s*(-?\d{1,3})\s*(?:℃|°C|度|[Cc](?![A-Za-z]))"
            r"|(-?\d{1,3})\s*(?:℃|°C|度)(?:道间温度|层间温度|道间|层间)"
            r")"
        ),
        0.94,
    ),
    (
        TokenCategory.TEMPERATURE_HINT,
        re.compile(r"(-?\d{1,3})\s*(?:℃|°C|度|[Cc](?![A-Za-z]))"),
        0.95,
    ),
    (
        TokenCategory.COATING_HINT,
        re.compile(r"(?:低氢型|碱性低氢|钛钙型|酸性焊条|纤维素型|药芯|实芯)"),
        0.86,
    ),
    (
        TokenCategory.PROCESS_HINT,
        re.compile(r"(?:手工电弧焊|二保焊|埋弧焊|角焊缝|对接焊|桥梁板|风电塔筒|低温|返修)"),
        0.84,
    ),
)


def build_nfkc_byte_span_map(raw_text: str) -> tuple[str, list[ByteCharSpan]]:
    """Normalize text with NFKC while recording exact UTF-8 byte spans per char."""
    spans: list[ByteCharSpan] = []
    norm_chars: list[str] = []
    byte_cursor = 0

    for char_idx, raw_ch in enumerate(raw_text):
        ch_bytes = len(raw_ch.encode("utf-8"))
        b_start = byte_cursor
        b_end = byte_cursor + ch_bytes
        byte_cursor = b_end

        if raw_ch in _ZERO_WIDTH_CHARS or unicodedata.category(raw_ch) == "Cf":
            continue

        expanded = unicodedata.normalize("NFKC", raw_ch)
        for norm_ch in expanded:
            if norm_ch in _ZERO_WIDTH_CHARS:
                continue
            norm_chars.append(norm_ch)
            spans.append(
                ByteCharSpan(
                    norm_char=norm_ch,
                    raw_byte_start=b_start,
                    raw_byte_end=b_end,
                    raw_char_start=char_idx,
                    raw_char_end=char_idx + 1,
                )
            )
    return "".join(norm_chars), spans


def _canonicalize_token_text(category: TokenCategory, text: str) -> str:
    cleaned = re.sub(r"\s+", "", text)
    if cleaned.upper().startswith("AWS"):
        cleaned = cleaned[3:]
    if cleaned in SHORTHAND_CANONICAL_MAP:
        return SHORTHAND_CANONICAL_MAP[cleaned]
    if category == TokenCategory.FILLER_CODE:
        return cleaned.upper()
    if category == TokenCategory.BASE_METAL:
        return cleaned
    return cleaned


def scan_welding_tokens(
    raw_text: str,
) -> tuple[str, list[ElectrodeToken], int | None, int | None, int | None, bool]:
    """Scan normalized text into non-overlapping tokens with verified UTF-8 byte spans."""
    normalized, span_map = build_nfkc_byte_span_map(raw_text)
    raw_bytes = raw_text.encode("utf-8")
    occupied = [False] * len(normalized)
    candidates: list[tuple[int, int, TokenCategory, str, float]] = []

    for category, pattern, base_conf in _LEX_RULES:
        for match in pattern.finditer(normalized):
            start, end = match.span()
            if start == end:
                continue
            candidates.append((start, end, category, match.group(0), base_conf))

    # Deterministic priority: earlier start, longer span, rule order implicit via stable sort
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))

    tokens: list[ElectrodeToken] = []
    detected_temp_c: int | None = None
    detected_preheat_c: int | None = None
    detected_interpass_c: int | None = None
    all_offsets_ok = True

    for start, end, category, matched_text, conf in candidates:
        if any(occupied[pos] for pos in range(start, end)):
            continue
        for pos in range(start, end):
            occupied[pos] = True

        first_span = span_map[start]
        last_span = span_map[end - 1]
        raw_b_start = first_span.raw_byte_start
        raw_b_end = last_span.raw_byte_end
        raw_c_start = first_span.raw_char_start
        raw_c_end = last_span.raw_char_end

        slice_from_bytes = raw_bytes[raw_b_start:raw_b_end].decode("utf-8", errors="strict")
        slice_from_chars = raw_text[raw_c_start:raw_c_end]
        if slice_from_bytes != slice_from_chars:
            all_offsets_ok = False

        canonical_hint = _canonicalize_token_text(category, matched_text)
        if category == TokenCategory.TEMPERATURE_HINT:
            temp_match = re.search(r"-?\d{1,3}", matched_text)
            if temp_match:
                val = int(temp_match.group(0))
                if -100 <= val <= 400:
                    detected_temp_c = val
        elif category == TokenCategory.PREHEAT_TEMP:
            temp_match = re.search(r"-?\d{1,3}", matched_text)
            if temp_match:
                val = int(temp_match.group(0))
                if -100 <= val <= 400:
                    detected_preheat_c = val
        elif category == TokenCategory.INTERPASS_TEMP:
            temp_match = re.search(r"-?\d{1,3}", matched_text)
            if temp_match:
                val = int(temp_match.group(0))
                if -100 <= val <= 400:
                    detected_interpass_c = val

        tokens.append(
            ElectrodeToken(
                token_id=f"tok_{len(tokens) + 1:02d}",
                category=category,
                normalized_text=matched_text,
                canonical_hint=canonical_hint,
                raw_slice=slice_from_bytes,
                raw_byte_start=raw_b_start,
                raw_byte_end=raw_b_end,
                raw_char_start=raw_c_start,
                raw_char_end=raw_c_end,
                confidence=conf,
            )
        )

    return (
        normalized,
        tokens,
        detected_temp_c,
        detected_preheat_c,
        detected_interpass_c,
        all_offsets_ok,
    )
