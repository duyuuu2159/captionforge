import tempfile
import unittest
from pathlib import Path

from captionforge import CaptionError, Timeline, load, parse, save

SRT = (
    "\ufeff001\r\n  000:00:01,000\t --> 00:00:02.100 X1:22 X2:10\r"
    "<b>中</b>文：00:00:01,000\r\nsecond line\u2028continues\n \t\n"
    "00:00:03,400 --> 00:00:08,000\n终"
)
VTT = (
    "\ufeffWEBVTT - 上海\nKind: captions\n\nNOTE source 00:01.000\n\n"
    "STYLE\n::cue { color: teal; }\n\nREGION\nid:abc\n\n"
    "标题\n00:01.000 --> 00:04.000 align:start\n"
    "<v Lin>风<00:02.000>吹\n<00:03.000>过</v>\n"
)


class DocumentTests(unittest.TestCase):
    def test_zero_shift_keeps_mixed_line_endings_and_bom(self):
        for raw, kind in [(SRT, "srt"), (VTT, "vtt")]:
            document = parse(raw, kind)
            self.assertEqual(document.retime(Timeline.shift(0)).source, raw)

    def test_only_timestamp_spans_are_replaced(self):
        document = parse(SRT, "srt")
        first, second = document.cues
        self.assertEqual(first.identifier, "001")
        self.assertEqual(second.line, 6)
        self.assertIsNone(second.identifier)
        self.assertEqual(first.text, "<b>中</b>文：00:00:01,000\nsecond line\u2028continues")
        changed = document.retime(Timeline.shift(300))
        self.assertEqual(document.source, SRT)
        self.assertIn("000:00:01,300\t --> 00:00:02.400 X1:22 X2:10\r", changed.source)
        self.assertEqual(changed.cues[0].text, first.text)
        self.assertEqual(changed.retime(Timeline.shift(-300)).source, SRT)

    def test_vtt_inline_anchors_and_metadata(self):
        document = parse(VTT, "vtt")
        self.assertEqual(document.cues[0].identifier, "标题")
        changed = document.retime(Timeline.anchors((1000, 3000), (3000, 6000)))
        self.assertEqual(changed.cues[0].inline_ms, (4500, 6000))
        self.assertIn("00:03.000 --> 00:07.500 align:start", changed.source)
        self.assertIn("风<00:04.500>吹\n<00:06.000>过", changed.source)
        self.assertEqual(changed.source.split("标题")[0], VTT.split("标题")[0])

    def test_short_vtt_can_expand_to_hour(self):
        shifted = parse(VTT, "vtt").retime(Timeline.shift(3598000))
        self.assertIn("59:59.000 --> 01:00:02.000", shifted.source)
        self.assertIn("<01:00:00.000>", shifted.source)

    def test_empty_payload_still_a_cue(self):
        document = parse("00:00:01,000 --> 00:00:02,000", "srt")
        self.assertEqual(document.cues[0].text, "")

    def test_reject_bad_input(self):
        for source, kind in [
            ("", "srt"),
            ("\0", "srt"),
            (SRT, "ass"),
            ("WEBVTT\n\nNOTE no cues", "vtt"),
            ("\nWEBVTT\n\n00:01.000 --> 00:02.000", "vtt"),
            ("WEBVTT\n00:01.000 --> 00:02.000", "vtt"),
            ("WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:00.000\n\n" + VTT, "vtt"),
            ("WEBVTT\n\n00:00:00,000 --> 00:00:02,000", "vtt"),
            ("WEBVTT\n\nNOTE hi\n00:00.000 --> 00:02.000", "vtt"),
            (VTT.replace("<00:02.000>", "<00:02.0>"), "vtt"),
            ("name\n00:00:01,000 --> 00:00:02,000", "srt"),
            ("00:00:01,000 --> 00:00:02,000\n2\n00:00:03,000 --> 00:00:04,000", "srt"),
            ("00:00:01,000 --> 00:00:02,000 --> 00:00:03,000", "srt"),
        ]:
            with self.subTest(source=source[:36]), self.assertRaises(CaptionError):
                parse(source, kind)

    def test_bad_input_encoding(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "not-utf8.srt"
            path.write_bytes(b"1\n\xff\xfe")
            with self.assertRaisesRegex(CaptionError, "byte 2"):
                load(path)

    def test_output_transcoding_not_silent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "wrong.srt"
            with self.assertRaisesRegex(CaptionError, "format conversion"):
                save(parse(VTT, "vtt"), path)
            self.assertFalse(path.exists())

    def test_refuses_duration_collapse(self):
        short = parse("00:00:00,000 --> 00:00:00,001\n一", "srt")
        with self.assertRaisesRegex(CaptionError, "cue 1, line 1"):
            short.retime(Timeline.anchors((0, 0), (10, 1)))

    def test_refuses_inline_collapse(self):
        short = parse("WEBVTT\n\n00:00.000 --> 00:01.000\n甲<00:00.001>乙", "vtt")
        with self.assertRaisesRegex(CaptionError, "inline"):
            short.retime(Timeline.anchors((0, 0), (10, 1)))

    def test_utf8_disk_roundtrip_keeps_every_byte(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "访谈.SRT"
            dest = Path(directory) / "恢复.srt"
            source.write_bytes(SRT.encode("utf-8"))
            save(load(source).retime(Timeline.shift(0)), dest)
            self.assertEqual(source.read_bytes(), dest.read_bytes())
