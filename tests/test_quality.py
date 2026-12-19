import random
import unittest

from captionforge import CaptionError, Timeline, diagnose, format_time, parse, visible_units


def sample(ranges, text="A"):
    return parse(
        "\n\n".join(
            f"{format_time(start)} --> {format_time(end)}\n{text}" for start, end in ranges
        ),
        "srt",
    )


class QualityTests(unittest.TestCase):
    def test_layout_limits_report_line_and_width_findings(self):
        document = sample([(0, 2000)], "12345\n你好世界")
        findings = diagnose(document, max_line_units=4, max_lines=1)
        self.assertEqual([item.code for item in findings], ["TOO_MANY_LINES", "LONG_LINE"])
        self.assertEqual(findings[0].line_count, 2)
        self.assertEqual((findings[1].text_line, findings[1].units), (1, 5))

    def test_layout_limits_reject_invalid_values(self):
        for kwargs in ({"max_line_units": 0}, {"max_line_units": 1001}, {"max_lines": 0}, {"max_lines": 11}):
            with self.subTest(kwargs=kwargs), self.assertRaises(CaptionError):
                diagnose(sample([(0, 1000)]), **kwargs)

    def test_normalization_and_ignored_marks(self):
        self.assertEqual(visible_units("<b>你 好</b> &amp; e\u0301!"), 5)
        self.assertEqual(visible_units("<v Name>中<00:00.120>文</v>"), 2)
        self.assertEqual(visible_units("<c.cyan> \n&nbsp;\u200b</c>"), 0)
        self.assertEqual(visible_units("A < B"), 3)

    def test_exact_reading_threshold(self):
        self.assertEqual(diagnose(sample([(0, 1000)], "汉" * 17)), ())
        result = diagnose(sample([(0, 500)], "汉" * 9))
        self.assertEqual(result[0].code, "READING_SPEED")
        self.assertEqual((result[0].units, result[0].cps), (9, 18.0))

    def test_rejects_bad_limit(self):
        for value in [0, 1001, -5, 0.1, True]:
            with self.assertRaises(CaptionError):
                diagnose(sample([(0, 1000)]), value)

    def test_empty_and_invalid_duration_independent(self):
        captions = sample([(20, 10), (30, 30)], "<i></i>")
        problems = diagnose(captions)
        self.assertEqual(
            [item.code for item in problems],
            ["EMPTY_TEXT", "INVALID_DURATION", "EMPTY_TEXT", "INVALID_DURATION"],
        )
        with self.assertRaises(CaptionError):
            captions.retime(Timeline.shift(50))

    def test_inline_outside_cue_is_reported(self):
        captions = parse("WEBVTT\n\n00:00.500 --> 00:01.000\nA<00:01.100>B", "vtt")
        self.assertEqual(diagnose(captions)[0].code, "INVALID_INLINE")
        with self.assertRaisesRegex(CaptionError, "inline"):
            captions.retime(Timeline.shift(0))

    def test_nonadjacent_nested_and_boundaries(self):
        document = sample([(0, 9000), (1000, 1500), (2000, 4000), (9000, 10000)])
        self.assertEqual(
            [(item.cue, item.other_cue, item.overlap_ms) for item in diagnose(document)],
            [(2, 1, 500), (3, 1, 2000)],
        )

    def test_detects_out_of_order_even_without_overlap(self):
        result = diagnose(sample([(2000, 4000), (0, 1000)]))
        self.assertEqual([item.code for item in result], ["OUT_OF_ORDER"])

    def test_randomized_overlap_witnesses_match_brute_force(self):
        rng = random.Random(728)
        for _ in range(15):
            intervals = [(rng.randrange(20), rng.randrange(20)) for _ in range(25)]
            document = sample([(start * 100, end * 100) for start, end in intervals])
            reported = {
                item.cue: item.overlap_ms
                for item in diagnose(document)
                if item.code == "OVERLAP"
            }
            sorted_cues = sorted(document.cues, key=lambda cue: cue.start_ms)
            expected = {}
            for index, cue in enumerate(sorted_cues):
                longest = max(
                    (
                        min(prior.end_ms, cue.end_ms) - cue.start_ms
                        for prior in sorted_cues[:index]
                    ),
                    default=0,
                )
                if longest > 0:
                    expected[cue.number] = longest
            self.assertEqual(reported, expected)
