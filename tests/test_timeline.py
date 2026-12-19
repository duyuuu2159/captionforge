import random
import unittest
from fractions import Fraction

from captionforge import CaptionError, Timeline, format_time, parse_time
from captionforge.timeline import MAX_MS


class TimelineTests(unittest.TestCase):
    def test_commas_and_dots(self):
        self.assertEqual(parse_time("01:02:03,004"), 3723004)
        self.assertEqual(parse_time("02:03.004"), 123004)

    def test_rejects_malformed_time(self):
        for value in (
            "60:00.000",
            "00:60.000",
            "00:00:00.1",
            "00:01,000",
            "0:00:01.000",
            "１２:00.000",
            "000000000:00:00.000",
            "01:02.003x",
            "00:00:00.000\n",
        ):
            with self.subTest(value=value), self.assertRaises(CaptionError):
                parse_time(value)

    def test_short_timestamp_expands_at_an_hour(self):
        self.assertEqual(format_time(3599999, "00:00.000"), "59:59.999")
        self.assertEqual(format_time(3600000, "00:00.000"), "01:00:00.000")
        self.assertEqual(format_time(10, "000:00:00,000"), "000:00:00,010")

    def test_random_roundtrip(self):
        rng = random.Random(141592)
        for ms in [0, MAX_MS] + [rng.randrange(MAX_MS) for _ in range(300)]:
            for like in ["00:00.000", "00:00:00,000", "000:00:00.000"]:
                self.assertEqual(parse_time(format_time(ms, like)), ms)

    def test_shift_and_bounds(self):
        self.assertEqual(Timeline.shift(-225).map_ms(225), 0)
        for timeline, at in [(Timeline.shift(-1), 0), (Timeline.shift(1), MAX_MS)]:
            with self.assertRaises(CaptionError):
                timeline.map_ms(at)

    def test_refuses_non_integer_inputs(self):
        for value in [True, 5.5, "1"]:
            with self.assertRaises(CaptionError):
                Timeline.shift(value)
            with self.assertRaises(CaptionError):
                Timeline.anchors((0, 0), (1, value))
            with self.assertRaises(CaptionError):
                format_time(value)

    def test_anchors_exact_interpolation_and_extrapolation(self):
        timeline = Timeline.anchors((11000, 12000), (611000, 614000))
        for ms, expected in [
            (11000, 12000),
            (611000, 614000),
            (311000, 313000),
            (1000, 1967),
            (1211000, 1216000),
        ]:
            self.assertEqual(timeline.map_ms(ms), expected)

    def test_ties_round_to_later_millisecond(self):
        timeline = Timeline.anchors((10, 12), (20, 17))
        self.assertEqual(timeline.map_ms(9), 12)
        self.assertEqual(timeline.map_ms(11), 13)

    def test_rejects_negative_submillisecond_before_rounding(self):
        with self.assertRaisesRegex(CaptionError, "negative"):
            Timeline.anchors((1, 0), (11, 1)).map_ms(0)

    def test_bad_anchor_pairs(self):
        for pair in [(1, 3), (0, 3), (2, 2), (2, 1), (2, -1), (2, MAX_MS + 1)]:
            with self.subTest(pair=pair), self.assertRaises(CaptionError):
                Timeline.anchors((1, 2), pair)

    def test_exact_random_scaling_at_long_durations(self):
        rng = random.Random(1031)
        for _ in range(200):
            source_span = rng.randrange(1, MAX_MS)
            target_span = rng.randrange(1, MAX_MS)
            timeline = Timeline.anchors((0, 0), (source_span, target_span))
            sample = rng.randrange(source_span)
            target = Fraction(sample * target_span, source_span)
            self.assertEqual(timeline.map_ms(sample), int(target + Fraction(1, 2)))
            self.assertEqual(timeline.map_ms(source_span), target_span)
