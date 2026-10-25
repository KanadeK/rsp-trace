import random
import shlex
import unittest
from dataclasses import replace

from rsp_trace.core import Limits, TraceError, tokenize


def values(text, dialect="gcc13"):
    return [item["value"] for item in tokenize(text.encode(), "args.rsp", dialect)]


class LexerTests(unittest.TestCase):
    def test_seeded_argument_roundtrip_with_independent_encoders(self):
        rng = random.Random(20261025)
        alphabet = "abcXYZ019 -_/'\"\\\t\n\ré中$`"
        expected = [
            "".join(rng.choice(alphabet) for _ in range(rng.randrange(30))) for _ in range(300)
        ]
        legacy = " ".join(
            '""'
            if not item
            else "".join("\\" + char if char in " \t\r\n\v\f\\\"'" else char for char in item)
            for item in expected
        )
        modern = " ".join(shlex.quote(item) for item in expected)
        self.assertEqual(values(legacy, "gcc13"), expected)
        self.assertEqual(values(modern, "gcc15"), expected)

    def test_common_quoting_and_adjacent_fragments(self):
        for dialect in ("gcc13", "gcc15"):
            self.assertEqual(
                values('one "two three" four\'five\' ""', dialect),
                ["one", "two three", "fourfive", ""],
            )

    def test_all_ascii_whitespace(self):
        self.assertEqual(values(" a\tb\rc\nd\ve\ff "), list("abcdef"))

    def test_unicode_whitespace_is_literal(self):
        self.assertEqual(values("x\u00a0y"), ["x\u00a0y"])

    def test_no_variable_glob_comment_or_command_expansion(self):
        self.assertEqual(
            values("$VALUE *.c #comment `whoami`"), ["$VALUE", "*.c", "#comment", "`whoami`"]
        )

    def test_legacy_backslashes_in_all_quote_contexts(self):
        self.assertEqual(values(r'''a\ b 'c\d' "e\f"'''), ["a b", "cd", "ef"])

    def test_modern_quote_sensitive_backslashes(self):
        self.assertEqual(values(r'''a\ b 'c\d' "e\f"''', "gcc15"), ["a b", r"c\d", r"e\f"])

    def test_modern_double_quote_escapes(self):
        self.assertEqual(values(r'''"a\$b\`c\"d\\e"''', "gcc15"), ['a$b`c"d\\e'])

    def test_newline_escape_profiles(self):
        self.assertEqual(values("ab\\\ncd"), ["ab\ncd"])
        self.assertEqual(values("ab\\\ncd", "gcc15"), ["abcd"])
        self.assertEqual(values("'ab\\\ncd'", "gcc15"), ["ab\\\ncd"])

    def test_crlf_not_silently_normalized(self):
        self.assertEqual(values("ab\\\r\ncd", "gcc15"), ["ab\r", "cd"])

    def test_origins_preserve_utf8_offsets(self):
        tokens = tokenize('é x\n  "two words"'.encode(), "a.rsp", "gcc13")
        self.assertEqual(
            tokens[1]["origin"], {"path": "a.rsp", "line": 1, "column": 3, "byte_offset": 3}
        )
        self.assertEqual(tokens[2]["origin"]["line"], 2)
        self.assertEqual(tokens[2]["origin"]["column"], 3)
        self.assertEqual(tokens[2]["origin"]["byte_offset"], 7)

    def test_empty_input_and_empty_quotes(self):
        self.assertEqual(values("   \n"), [])
        self.assertEqual(values("\"\" ''"), ["", ""])

    def test_strict_syntax_errors(self):
        for text in ['"unfinished', "unfinished\\"]:
            for dialect in ("gcc13", "gcc15"):
                with (
                    self.subTest(text=text, dialect=dialect),
                    self.assertRaises(TraceError) as caught,
                ):
                    values(text, dialect)
                self.assertEqual(caught.exception.finding["code"], "RP005")

    def test_encoding_and_nul_errors(self):
        for data in [b"\xff", b"\xef\xbb\xbf-x", b"-x\0ignored", b"x\\\0"]:
            with self.subTest(data=data), self.assertRaises(TraceError) as caught:
                tokenize(data, "a", "gcc13")
            self.assertEqual(caught.exception.finding["code"], "RP004")

    def test_argument_and_file_limits(self):
        for data, limits in [
            (b"a b c", replace(Limits(), arguments=2)),
            (b"abc", replace(Limits(), argument_bytes=2)),
            (b"abc", replace(Limits(), file_bytes=2)),
        ]:
            with self.subTest(limits=limits), self.assertRaises(TraceError):
                tokenize(data, "a", "gcc13", limits)
