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
        self.assertIn("3 cues, 0 findings", result.stdout)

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
        with patch("captionforge.export.os.fsync", side_effect=OSError("full disk")):
            with self.assertRaisesRegex(OSError, "full disk"):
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
        with patch(f"captionforge.export.os.{operation}", side_effect=OSError("not supported")):
            with self.assertRaisesRegex(OSError, "not supported"):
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
