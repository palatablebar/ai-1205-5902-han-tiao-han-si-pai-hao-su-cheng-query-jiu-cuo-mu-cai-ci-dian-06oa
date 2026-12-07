"""Unit tests for M1 electrode_code_lexer (including  byte offset restoration)."""

from __future__ import annotations

import unittest

from welding_rod_query.electrode_code_lexer import ElectrodeLexerService, TokenCategory


class TestElectrodeCodeLexer(unittest.TestCase):
    """Independent tests for M1 electrode_code_lexer without HTTP server."""

    def setUp(self) -> None:
        self.lexer = ElectrodeLexerService()

    def test_emoji_and_fullwidth_byte_offsets(self) -> None:
        """Restore exact UTF-8 byte offsets across 4-byte emoji and fullwidth ASCII."""
        raw = "🔥紧急返修⚡Ｅ７０１８与Ｊ５０７焊条对焊Q355B"
        raw_bytes = raw.encode("utf-8")
        result = self.lexer.tokenize(raw)

        self.assertTrue(result.byte_offsets_verified)
        self.assertEqual(result.raw_byte_length, len(raw_bytes))

        e7018_tok = next(t for t in result.tokens if t.canonical_hint == "E7018")
        self.assertEqual(e7018_tok.raw_slice, "Ｅ７０１８")
        self.assertEqual(
            raw_bytes[e7018_tok.raw_byte_start:e7018_tok.raw_byte_end].decode("utf-8"),
            "Ｅ７０１８",
        )
        self.assertEqual(
            self.lexer.restore_span_text(raw, e7018_tok.raw_byte_start, e7018_tok.raw_byte_end),
            "Ｅ７０１８",
        )

        j507_tok = next(t for t in result.tokens if t.canonical_hint == "J507")
        self.assertEqual(
            raw_bytes[j507_tok.raw_byte_start:j507_tok.raw_byte_end].decode("utf-8"),
            "Ｊ５０７",
        )

    def test_variation_selector_and_zero_width_noise(self) -> None:
        """Zero-width joiners and emoji variation selectors do not shift byte spans."""
        raw = "🛠️\u200b焊工急需\ufe0f 507焊条 配 Ｑ４６０Ｄ"
        raw_bytes = raw.encode("utf-8")
        result = self.lexer.tokenize(raw)

        self.assertTrue(result.byte_offsets_verified)
        self.assertIn("J507", result.extracted_filler_hints)
        self.assertIn("Q460D", result.extracted_metal_hints)
        for tok in result.tokens:
            reconstructed = raw_bytes[tok.raw_byte_start:tok.raw_byte_end].decode("utf-8")
            self.assertEqual(reconstructed, tok.raw_slice)

    def test_aws_and_gb_wire_codes_extracted(self) -> None:
        """Recognize flux-cored and solid wire codes such as ER70S-6 and E71T-9C-J."""
        result = self.lexer.tokenize("风电塔筒用 ER70S-6 或 E71T-9C-J 药芯丝")
        self.assertIn("ER70S-6", result.extracted_filler_hints)
        self.assertIn("E71T-9C-J", result.extracted_filler_hints)

    def test_welder_shorthand_mapping(self) -> None:
        """Map workshop shorthands like 二保实芯丝 and 422焊条 to canonical hints."""
        result = self.lexer.tokenize("车间用二保实芯丝还是422焊条")
        self.assertIn("ER50-6", result.extracted_filler_hints)
        self.assertIn("J422", result.extracted_filler_hints)

    def test_negative_temperature_extraction(self) -> None:
        """Extract negative Celsius service temperature hint from query."""
        result = self.lexer.tokenize("S355J2+N 低温 -40℃ 节点用 E7018-1")
        self.assertEqual(result.detected_temp_c, -40)
        temp_tokens = [t for t in result.tokens if t.category == TokenCategory.TEMPERATURE_HINT]
        self.assertEqual(len(temp_tokens), 1)

    def test_preheat_and_interpass_are_separate_from_service_temp(self) -> None:
        """Preheat/interpass temperatures never contaminate the service temperature."""
        result = self.lexer.tokenize("预热150℃ 道间温度不高于200℃ Q355B对接Q460D")
        self.assertIsNone(result.detected_temp_c)
        self.assertEqual(result.detected_preheat_temp_c, 150)
        self.assertEqual(result.detected_interpass_temp_c, 200)
        categories = {t.category for t in result.tokens}
        self.assertIn(TokenCategory.PREHEAT_TEMP, categories)
        self.assertIn(TokenCategory.INTERPASS_TEMP, categories)
        self.assertNotIn(TokenCategory.TEMPERATURE_HINT, categories)

    def test_thermal_conditions_are_order_invariant(self) -> None:
        """Same thermal inputs in either textual order yield the same snapshot."""
        first = self.lexer.tokenize("预热150℃ 道间温度200℃ Q355B对接Q460D")
        second = self.lexer.tokenize("道间温度200℃ 预热150℃ Q355B对接Q460D")
        self.assertEqual(first.thermal_conditions(), second.thermal_conditions())
        self.assertEqual(first.thermal_conditions()["preheat_temp_c"], 150)
        self.assertEqual(first.thermal_conditions()["interpass_temp_c"], 200)
        self.assertIsNone(first.thermal_conditions()["service_temp_c"])

    def test_service_temp_still_extracted_alone(self) -> None:
        """A bare ℃ value remains a service temperature hint."""
        result = self.lexer.tokenize("Q355B对接Q460D -20℃")
        self.assertEqual(result.detected_temp_c, -20)
        self.assertIsNone(result.detected_preheat_temp_c)
        self.assertIsNone(result.detected_interpass_temp_c)

    def test_non_welding_query_has_zero_domain_coverage(self) -> None:
        """Non-welding query yields empty hints and zero domain token coverage."""
        result = self.lexer.tokenize("帮我预订明天上午去上海的高铁票")
        self.assertEqual(result.extracted_filler_hints, ())
        self.assertEqual(result.extracted_metal_hints, ())
        self.assertEqual(result.domain_token_coverage, 0.0)

    def test_invalid_byte_range_raises_value_error(self) -> None:
        """restore_span_text validates byte boundaries."""
        with self.assertRaises(ValueError):
            self.lexer.restore_span_text("E7018", -1, 3)
        with self.assertRaises(ValueError):
            self.lexer.restore_span_text("E7018", 4, 2)


if __name__ == "__main__":
    unittest.main()
