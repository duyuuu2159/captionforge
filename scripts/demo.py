"""Exercise the installed CLI on the bundled captions without touching existing files."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from captionforge import load

ROOT = Path(__file__).resolve().parents[1]


def run(*args: str | Path, expected: int = 0) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "captionforge", *map(str, args)],
        cwd=ROOT,
        timeout=30,
        check=False,
    )
    if result.returncode != expected:
        raise RuntimeError(f"expected status {expected}, got {result.returncode}")


def main() -> None:
    with TemporaryDirectory(prefix="captionforge-demo-") as directory:
        output = Path(directory) / "interview.synced.srt"
        karaoke = Path(directory) / "song.vtt"
        restored = Path(directory) / "restored.vtt"
        report = Path(directory) / "review.json"
        run(
            "sync",
            "examples/interview.srt",
            "--anchor",
            "00:11.000=00:12.000",
            "--anchor",
            "10:11.000=10:14.000",
            "-o",
            output,
        )
        starts = [cue.start_ms for cue in load(output).cues]
        if starts != [1967, 12000, 614000]:
            raise RuntimeError(f"unexpected cue starts: {starts}")
        run("sync", "examples/karaoke.vtt", "--shift-ms", "-125", "-o", karaoke)
        run("sync", karaoke, "--shift-ms", "125", "-o", restored)
        if restored.read_bytes() != (ROOT / "examples/karaoke.vtt").read_bytes():
            raise RuntimeError("restored WebVTT does not match the input")
        run("check", "examples", "--report", report, expected=1)
        summary = json.loads(report.read_bytes())["summary"]
        if summary != {"inputs": 3, "findings": 4, "errors": 0}:
            raise RuntimeError(f"unexpected report: {summary}")
        print("Verified: two anchors, WebVTT byte round-trip, batch JSON.")


if __name__ == "__main__":
    main()
