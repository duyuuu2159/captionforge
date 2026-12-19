"""Command-line entry point. Exit 0: clear/saved, 1: findings, 2: input or I/O error."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from .document import load
from .export import publish_new, save
from .quality import Finding, diagnose, validate_layout_limits, validate_limit
from .timeline import CaptionError, Timeline, format_time, parse_time


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captionforge", description="Local SRT and WebVTT calibration and quality checks."
    )
    sub = parser.add_subparsers(required=True, dest="command")
    check = sub.add_parser("check", help="Inspect files and directories; never modify them")
    check.add_argument(
        "paths", nargs="+", type=Path, help="Files or directories (not recursive)"
    )
    check.add_argument(
        "--max-cps", type=int, default=17, help="Integer reading-speed limit [17]"
    )
    check.add_argument(
        "--max-line-units", type=int,
        help="Optional per-line visible-character limit (1–1000; CJK characters count as one)",
    )
    check.add_argument(
        "--max-lines", type=int, help="Optional maximum text lines per cue (1–10)"
    )
    check.add_argument(
        "--json", action="store_true", help="Print a JSON report instead of text"
    )
    check.add_argument("--report", type=Path, help="Also write JSON to a new .json file")

    sync = sub.add_parser("sync", help="Apply a fixed offset or a two-anchor calibration")
    sync.add_argument("input", type=Path, help="UTF-8 .srt or .vtt")
    mode = sync.add_mutually_exclusive_group(required=True)
    mode.add_argument("--shift-ms", type=int, help="Signed offset in milliseconds")
    mode.add_argument(
        "--anchor",
        action="append",
        metavar="SUBTITLE=VIDEO",
        help="Use twice, in chronological order (e.g. 00:11.000=00:12.000)",
    )
    destination = sync.add_mutually_exclusive_group(required=True)
    destination.add_argument("-o", "--output", type=Path, help="New file; same format as input")
    destination.add_argument(
        "--dry-run", action="store_true", help="Validate all times and preview without writing"
    )
    return parser


def _anchor(value: str) -> tuple[int, int]:
    before, separator, after = value.partition("=")
    if not separator:
        raise CaptionError("expected --anchor SUBTITLE=VIDEO")
    return parse_time(before.strip()), parse_time(after.strip())


def _sync(args: argparse.Namespace) -> int:
    if args.shift_ms is not None:
        timeline = Timeline.shift(args.shift_ms)
    else:
        if len(args.anchor) != 2:
            raise CaptionError("supply exactly two --anchor SUBTITLE=VIDEO values")
        timeline = Timeline.anchors(_anchor(args.anchor[0]), _anchor(args.anchor[1]))
    original = load(args.input)
    result = original.retime(timeline)
    if args.output is not None:
        save(result, args.output)
    action = f"Saved {args.output}" if args.output is not None else "Preview (no file written)"
    print(f"{action}: {len(result.cues)} cues")
    for index in dict.fromkeys((0, len(result.cues) - 1)):
        before, after = original.cues[index], result.cues[index]
        print(
            f"  #{after.number}: {format_time(before.start_ms)}"
            f" -> {format_time(after.start_ms)}"
            f" ({after.start_ms - before.start_ms:+d} ms)"
        )
    return 0


@dataclass(frozen=True, slots=True)
class _Row:
    path: Path
    cues: int = 0
    findings: tuple[Finding, ...] = ()
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "cues": self.cues,
            "findings": [finding.as_dict() for finding in self.findings],
            "error": self.error,
        }


def _inspect(
    path: Path, max_cps: int, max_line_units: int | None, max_lines: int | None
) -> _Row:
    try:
        document = load(path)
        return _Row(
            path, len(document.cues),
            diagnose(document, max_cps, max_line_units=max_line_units, max_lines=max_lines),
        )
    except (OSError, CaptionError) as exc:
        return _Row(path, error=str(exc))


def _batch(
    paths: list[Path], max_cps: int, max_line_units: int | None, max_lines: int | None
) -> list[_Row]:
    rows: list[_Row] = []
    for path in paths:
        try:
            if path.is_dir():
                files = sorted(
                    item
                    for item in path.iterdir()
                    if item.suffix.lower() in {".srt", ".vtt"} and item.is_file()
                )
                if not files:
                    raise CaptionError("directory contains no .srt or .vtt files")
                rows.extend(_inspect(item, max_cps, max_line_units, max_lines) for item in files)
            else:
                rows.append(_inspect(path, max_cps, max_line_units, max_lines))
        except (OSError, CaptionError) as exc:
            rows.append(_Row(path, error=str(exc)))
    return rows


def _check(args: argparse.Namespace) -> int:
    validate_limit(args.max_cps)
    validate_layout_limits(args.max_line_units, args.max_lines)
    if args.report is not None and args.report.suffix.lower() != ".json":
        raise CaptionError("--report requires a new .json path")
    rows = _batch(args.paths, args.max_cps, args.max_line_units, args.max_lines)
    count = sum(len(row.findings) for row in rows)
    errors = sum(row.error is not None for row in rows)
    if args.json or args.report is not None:
        report = {
            "schema_version": 1,
            "max_cps": args.max_cps,
            "max_line_units": args.max_line_units,
            "max_lines": args.max_lines,
            "summary": {"inputs": len(rows), "findings": count, "errors": errors},
            "files": [row.as_dict() for row in rows],
        }
        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.report is not None:
            publish_new(args.report, payload.encode("utf-8"))
        if args.json:
            sys.stdout.write(payload)
    if not args.json:
        for row in rows:
            if row.error is not None:
                print(f"{row.path}: ERROR: {row.error}")
            else:
                print(f"{row.path}: {row.cues} cues, {len(row.findings)} findings")
                for finding in row.findings:
                    print(f"  L{finding.line} #{finding.cue} {finding.code}: {finding.message}")
        print(f"{len(rows)} inputs, {count} findings, {errors} errors")
    return 2 if errors else int(bool(count))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = _arguments().parse_args(argv)
    try:
        return _sync(args) if args.command == "sync" else _check(args)
    except (CaptionError, OSError, UnicodeError) as exc:
        print(f"captionforge: {exc}", file=sys.stderr)
        return 2
