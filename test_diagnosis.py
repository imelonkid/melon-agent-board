import unittest

from diagnosis import parse_suggestion

OK = '{"routes": {"a.py": "b.py"}, "reason": "调整路由映射"}'


class ParseSuggestionTests(unittest.TestCase):
    def test_plain_json(self):
        self.assertEqual(parse_suggestion(OK), {"routes": {"a.py": "b.py"}, "reason": "调整路由映射"})

    def test_default_routes(self):
        self.assertEqual(parse_suggestion('{"reason": "无需改动"}'), {"routes": {}, "reason": "无需改动"})

    def test_empty_routes(self):
        self.assertEqual(parse_suggestion('{"routes": {}, "reason": "保持现状"}')["routes"], {})

    def test_fences(self):
        for fence in ("```json", "```JSON", "```Json", "```"):
            with self.subTest(fence=fence):
                self.assertEqual(parse_suggestion(fence + "\n" + OK + "\n```")["reason"], "调整路由映射")

    def test_fence_with_surrounding_whitespace(self):
        text = "\r\n ```json \n" + OK + "\n``` \t\n"
        self.assertEqual(parse_suggestion(text)["routes"], {"a.py": "b.py"})

    def test_unescaped_newlines_in_reason(self):
        text = '{"reason": "  第一行\n第二行\t结束  "}'
        self.assertEqual(parse_suggestion(text)["reason"], "第一行\n第二行\t结束")

    def test_allowed_edge_whitespace(self):
        self.assertEqual(parse_suggestion("\t\r\n" + OK + "\n\r\t")["reason"], "调整路由映射")

    def test_bad_texts(self):
        bad = [
            "", "   \t\r\n", "这是杂文", OK + OK, OK + " 尾部说明", "前言" + OK,
            "```json\n" + OK, OK + "\n```", "```python\n" + OK + "\n```",
            "```json\n" + OK + "\n```\n多余", "[]", '"文本"', "123", "null", "true",
            '{"reason": "中文", "extra": 1}', '{"routes": {"a": "b"}}',
            '{"reason": ""}', '{"reason": "   \n\t "}', '{"reason": "no chinese"}',
            '{"reason": 5}', '{"reason": null}', '{"reason": ["中文"]}',
            '{"routes": [], "reason": "中文"}', '{"routes": "a", "reason": "中文"}',
            '{"routes": {"a": 1}, "reason": "中文"}',
            '{"reason": "中文", "reason": "重复"}',
            '{"routes": {"a": "b", "a": "c"}, "reason": "中文"}',
            '{"reason": "\\u0000中文"}', '{"reason": "中文\\u007f"}',
            '{"reason": "\\u000b中文\\u000b"}', '{"reason": "\\u0085中文"}',
            '{"reason": "\\u001f中文\\u009f"}',
            '{"routes": {"a\\t": "b"}, "reason": "中文"}',
            '{"routes": {"a": "b\\nc"}, "reason": "中文"}',
            '{"routes": {"a": "\\u009fd"}, "reason": "中文"}',
        ]
        for text in bad:
            with self.subTest(text=repr(text)):
                with self.assertRaises(ValueError):
                    parse_suggestion(text)

    def test_raw_control_chars_at_edges(self):
        for ch in ("\x00", "\x0b", "\x1f", "\x7f", "\x85", "\x9f"):
            for text in (ch + OK, OK + ch, "```json\n" + ch + OK + "\n```"):
                with self.subTest(code=ord(ch)):
                    with self.assertRaises(ValueError):
                        parse_suggestion(text)

    def test_non_string_input(self):
        for value in (None, 1, b"{}", {}, [], ["reason"]):
            with self.subTest(kind=type(value).__name__):
                with self.assertRaises(ValueError):
                    parse_suggestion(value)


if __name__ == "__main__":
    unittest.main()
