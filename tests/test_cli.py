import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from captionforge import CaptionError, Timeline, load, save
from captionforge.cli import _markdown_cell

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def run(*args):
    return subprocess.run(
        [sys.executable, "-m", "captionforge", *map(str, args)],
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=20,
    )


class CLITests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.sample = self.folder / "发布 副本.srt"
        self.sample.write_bytes((EXAMPLES / "interview.srt").read_bytes())
        self.output = self.folder / "calibrated.srt"

    def assert_no_staging_files(self):
        self.assertFalse(list(self.folder.glob(".captionforge-*")))

    def test_clean_folder(self):
        result = run("check", self.folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("3 条字幕，0 项提示", result.stdout)

    def test_chinese_speed_hint_rounds_up_and_keeps_context(self):
        result = run("check", EXAMPLES / "review.srt")
        self.assertEqual(result.returncode, 1)
        self.assertIn("第 6 行 · #2 READING_SPEED", result.stdout)
        self.assertIn("延长至少 265 毫秒", result.stdout)
        self.assertIn("与第 1 条字幕重叠 500 毫秒", result.stdout)
        self.assertNotIn("开场介绍", result.stdout)
        md = run("check", EXAMPLES / "review.srt", "--markdown")
        self.assertIn("没有可见文字", md.stdout)
        self.assertIn("每秒 26.00 字", md.stdout)

    def test_english_opt_in_and_json_are_stable(self):
        args = ("check", EXAMPLES / "review.srt")
        self.assertIn("4 cues, 4 findings", run(*args, "--lang", "en").stdout)
        raw = run(*args, "--json")
        self.assertEqual(raw.stdout, run(*args, "--json", "--lang", "en").stdout)
        finding = json.loads(raw.stdout)["files"][0]["findings"][0]
        self.assertEqual(finding["message"], "26.00 CPS exceeds 17 CPS")

    def test_chinese_failure_and_preview_preserve_source(self):
        original = self.sample.read_bytes()
        args = ("sync", self.sample, "--dry-run", "--shift-ms")
        self.assertIn("预览（未写入文件）：3 条字幕", run(*args, "200").stdout)
        bad = run(*args, "-1001")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("第 1 条字幕", bad.stderr)
        self.assertIn("校时后时间为负", bad.stderr)
        self.assertEqual(self.sample.read_bytes(), original)
        self.assertEqual(list(self.folder.iterdir()), [self.sample])

    def test_bad_vtt_message_is_translated_only_for_display(self):
        path = self.folder / "坏.vtt"
        path.write_text("invalid", encoding="utf-8")
        self.assertIn("第 1 行：缺少 WEBVTT 文件头", run("check", path).stdout)
        data = json.loads(run("check", path, "--json").stdout)
        self.assertEqual(data["files"][0]["error"], "line 1: missing WEBVTT header")
        self.assertNotIn("hint", data["files"][0])

    def test_empty_directory_is_not_success(self):
        folder = self.folder / "empty"
        folder.mkdir()
        result = run("check", folder, "--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["summary"]["errors"], 1)

    def test_json_report_does_not_leak_cue_text(self):
        report = self.folder / "report.json"
        result = run("check", EXAMPLES, "--json", "--report", report)
        self.assertEqual(result.returncode, 1, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(json.loads(report.read_bytes()), payload)
        self.assertNotIn("开场介绍", result.stdout)
        self.assertEqual(payload["summary"], {"inputs": 3, "errors": 0, "findings": 4})
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["files"][-1]["findings"][0]["cps"], 26)

    def test_markdown_report_is_chinese_and_escapes_cells(self):
        review = self.folder / "需要复核.srt"
        review.write_bytes((EXAMPLES / "review.srt").read_bytes())
        result = run("check", review, "--markdown")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("# CaptionForge 字幕质量报告", result.stdout)
        self.assertIn("| 字幕 | 行 | 检查项 | 说明 |", result.stdout)
        self.assertEqual(
            _markdown_cell("a|b`c\r\n<d>"),
            "a\\|b\\`c  &lt;d&gt;",
        )

    def test_layout_limits_in_directory_markdown_and_json(self):
        self.sample.write_text(
            "1\n00:00:01,000 --> 00:00:04,000\n春夏秋冬\n山水\n", encoding="utf-8"
        )
        report = self.folder / "layout.json"
        args = ("check", self.folder, "--max-line-units", "3", "--max-lines", "1")
        md = run(*args, "--markdown", "--report", report)
        self.assertEqual(md.returncode, 1, md.stderr)
        self.assertIn("本条字幕共 2 行，超过上限 1 行", md.stdout)
        self.assertIn("字幕第 1 行有 4 个可见单位，超过上限 3", md.stdout)
        self.assertNotIn("春夏秋冬", md.stdout)
        payload = json.loads(report.read_bytes())
        self.assertEqual((payload["max_line_units"], payload["max_lines"]), (3, 1))
        self.assertEqual(payload, json.loads(run(*args, "--json", "--lang", "en").stdout))
        findings = {row["code"]: row for row in payload["files"][0]["findings"]}
        self.assertEqual(findings["TOO_MANY_LINES"]["line_count"], 2)
        self.assertEqual(findings["LONG_LINE"]["text_line"], 1)
        self.assertEqual(findings["LONG_LINE"]["units"], 4)
        self.assertEqual(run("check", self.sample).returncode, 0)

    def test_invalid_layout_limits_never_write_report(self):
        for flag, value in (("--max-lines", "11"), ("--max-line-units", "0")):
            target = self.folder / "invalid.json"
            result = run("check", self.sample, flag, value, "--report", target)
            self.assertEqual(result.returncode, 2)
            self.assertIn(flag, result.stderr)
            self.assertFalse(target.exists())

    def test_json_and_markdown_are_mutually_exclusive(self):
        result = run("check", self.sample, "--json", "--markdown")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not allowed with argument", result.stderr)

    def test_partial_failure_preserves_remaining_files(self):
        failed = self.folder / "损坏.vtt"
        failed.write_text("not a subtitle", encoding="utf-8")
        result = run("check", failed, self.sample, EXAMPLES / "review.srt", "--json")
        self.assertEqual(result.returncode, 2)
        rows = json.loads(result.stdout)["files"]
        self.assertIn("WEBVTT", rows[0]["error"])
        self.assertEqual(rows[1]["path"], str(self.sample))
        self.assertEqual(rows[1]["cues"], 3)
        self.assertEqual(len(rows[2]["findings"]), 4)

    def test_shift_and_restore(self):
        result = run("sync", self.sample, "--shift-ms", "-250", "-o", self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(load(self.output).cues[0].start_ms, 750)
        restored = self.folder / "restored.srt"
        result = run("sync", self.output, "--shift-ms", "250", "-o", restored)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(restored.read_bytes(), self.sample.read_bytes())

    def test_dry_run_and_real_anchors(self):
        args = (
            "sync",
            self.sample,
            "--anchor",
            "00:11.000=00:12.000",
            "--anchor",
            "10:11.000=10:14.000",
        )
        dry = run(*args, "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("+3000 ms", dry.stdout)
        self.assertEqual(list(self.folder.iterdir()), [self.sample])
        result = run(*args, "-o", self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c.start_ms for c in load(self.output).cues], [1967, 12000, 614000])

    def test_rejects_invalid_operations_without_partial_output(self):
        for mode in [
            ("--shift-ms", "-1001"),
            ("--anchor", "00:01.000=00:01.000"),
            ("--anchor", "bad", "--anchor", "bad"),
            ("--anchor", "00:01.000=00:01.000", "--shift-ms", "1"),
        ]:
            result = run("sync", self.sample, *mode, "-o", self.output)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse(self.output.exists())
            self.assert_no_staging_files()

    def test_no_overwriting_subtitles_or_report(self):
        report = self.folder / "report.json"
        report.write_bytes(b"reserved")
        original = self.sample.read_bytes()
        result = run("sync", self.sample, "--shift-ms", "200", "-o", self.sample)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.sample.read_bytes(), original)
        result = run("check", self.folder, "--report", report)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(report.read_bytes(), b"reserved")
        self.assert_no_staging_files()

    def test_fsync_failure_cleans_staging_file(self):
        with (
            patch("captionforge.export.os.fsync", side_effect=OSError("full disk")),
            self.assertRaisesRegex(OSError, "full disk"),
        ):
            save(load(self.sample), self.output)
        self.assertFalse(self.output.exists())
        self.assert_no_staging_files()

    def test_concurrent_exports_have_one_winner(self):
        doc = load(self.sample)

        def contender(delta):
            try:
                save(doc.retime(Timeline.shift(delta)), self.output)
            except CaptionError:
                return None
            return delta

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            winners = [n for n in executor.map(contender, range(1, 17)) if n is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(load(self.output).cues[0].start_ms, 1000 + winners[0])
        self.assert_no_staging_files()

    def test_unavailable_publish_operation_has_no_destructive_fallback(self):
        operation = "rename" if os.name == "nt" else "link"
        with (
            patch(f"captionforge.export.os.{operation}", side_effect=OSError("not supported")),
            self.assertRaisesRegex(OSError, "not supported"),
        ):
            save(load(self.sample), self.output)
        self.assertFalse(self.output.exists())
        self.assert_no_staging_files()

    def test_dangling_symlink_is_not_followed(self):
        missing = self.folder / "missing.srt"
        try:
            self.output.symlink_to(missing)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        with self.assertRaises(CaptionError):
            save(load(self.sample), self.output)
        self.assertFalse(missing.exists())
        self.assertTrue(self.output.is_symlink())
