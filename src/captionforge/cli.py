"""Command-line entry point. Exit 0: clear/saved, 1: findings, 2: input or I/O error."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .document import load
from .export import publish_new, save
from .quality import Finding, diagnose, validate_layout_limits, validate_limit
from .timeline import CaptionError, Timeline, format_time, parse_time


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captionforge", description="离线检查字幕质量，按固定偏移量或两组锚点校准 SRT 和 WebVTT。"
    )
    sub = parser.add_subparsers(required=True, dest="command")
    check = sub.add_parser("check", help="检查文件或目录，不修改原字幕")
    check.add_argument(
        "paths", nargs="+", type=Path, help="字幕文件或目录（只检查第一层）"
    )
    check.add_argument(
        "--max-cps", type=int, default=17, help="每秒可见字符上限，1–1000，默认 17"
    )
    check.add_argument(
        "--max-line-units", type=int, help="每行可见单位上限，1–1000；每个汉字计一个单位"
    )
    check.add_argument("--max-lines", type=int, help="每条字幕最多显示几行，1–10")
    output_format = check.add_mutually_exclusive_group()
    output_format.add_argument(
        "--json", action="store_true", help="输出稳定的 JSON 报告，适用于脚本"
    )
    output_format.add_argument(
        "--markdown",
        action="store_true",
        help="输出中文 Markdown 校对表",
    )
    check.add_argument("--report", type=Path, help="同时保存为新的 .json 文件，不覆盖已有文件")

    sync = sub.add_parser("sync", help="整体平移或按两组锚点校准")
    sync.add_argument("input", type=Path, help="UTF-8 .srt or .vtt")
    mode = sync.add_mutually_exclusive_group(required=True)
    mode.add_argument("--shift-ms", type=int, help="偏移毫秒数，正数延后，负数提前")
    mode.add_argument(
        "--anchor",
        action="append",
        metavar="SUBTITLE=VIDEO",
        help="按时间顺序指定两次「字幕时间=视频时间」，如 00:11.000=00:12.000",
    )
    destination = sync.add_mutually_exclusive_group(required=True)
    destination.add_argument("-o", "--output", type=Path, help="另存为新文件，扩展名与原文件相同")
    destination.add_argument(
        "--dry-run", action="store_true", help="检查全部时间戳，预览首尾变化，不写文件"
    )
    for command in (check, sync):
        command.add_argument("--lang", choices=("zh", "en"), default="zh",
                             help="终端提示语言（默认中文）；JSON 不变，Markdown 始终为中文")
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
    if args.lang == "zh":
        action = f"已另存为 {args.output}" if args.output is not None else "预览（未写入文件）"
        print(f"{action}：{len(result.cues)} 条字幕")
    else:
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
    # Display-only hint. as_dict() must retain the original schema and error text.
    hint: str | None = None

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
        return _Row(path, error=str(exc), hint=_error_zh(exc))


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
            rows.append(_Row(path, error=str(exc), hint=_error_zh(exc)))
    return rows


def _finding_zh(finding: Finding, limit: int) -> str:
    """Format from typed metrics; never translate the JSON report itself."""
    if finding.code == "READING_SPEED" and finding.duration_ms and finding.units:
        cps = finding.units * 1000 / finding.duration_ms
        # Round the minimum acceptable duration up to a whole millisecond.
        need = (finding.units * 1000 + limit - 1) // limit
        return (
            f"每秒 {cps:.2f} 字，超过上限 {limit}；"
            f"建议精简文字，或在不重叠时延长至少 {need - finding.duration_ms} 毫秒"
        )
    if finding.code == "LONG_LINE":
        return f"字幕第 {finding.text_line} 行有 {finding.units} 个可见单位，超过上限 {finding.limit}"
    if finding.code == "TOO_MANY_LINES":
        return f"本条字幕共 {finding.line_count} 行，超过上限 {finding.limit} 行"
    if finding.code == "OVERLAP":
        return f"与第 {finding.other_cue} 条字幕重叠 {finding.overlap_ms} 毫秒，请核对对白"
    if finding.code == "OUT_OF_ORDER":
        return f"开始时间早于上一条字幕（#{finding.other_cue}）"
    return {
        "EMPTY_TEXT": "没有可见文字，请检查是否只剩标签或空白",
        "INVALID_DURATION": "结束时间必须晚于开始时间",
        "INVALID_INLINE": "逐字时间戳须依次递增，且位于该条字幕的起止时间之间",
    }.get(finding.code, finding.message)


def _error_zh(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return f"找不到文件或目录：{exc.filename}"
    if isinstance(exc, PermissionError):
        return f"没有读写权限：{exc.filename}"
    message = str(exc)
    if message.startswith("refusing to overwrite "):
        return "文件已存在，请更换输出名称：" + message.removeprefix("refusing to overwrite ")
    if message.startswith("output must end in ."):
        return "输出文件须以 " + message.split(";")[0].split()[-1] + " 结尾，不支持格式转换"
    hit = re.fullmatch(r"invalid UTF-8 at byte (\d+)", message)
    if hit:
        return f"字节偏移 {hit[1]} 处不是有效的 UTF-8，请先转换编码"
    location = re.fullmatch(r"(?:cue (\d+), )?line (\d+): (.+)", message)
    prefix = ""
    if location:
        prefix = (f"第 {location[1]} 条字幕，" if location[1] else "") + f"第 {location[2]} 行："
        message = location[3]
    hints = {
        "expected --anchor SUBTITLE=VIDEO": "--anchor 格式应为 字幕时间=视频时间",
        "supply exactly two --anchor SUBTITLE=VIDEO values": "请按顺序提供两组 --anchor 字幕时间=视频时间",
        "both pairs of anchors must increase strictly": "字幕和视频的第二个锚点都必须晚于第一个",
        "expected MM:SS.mmm or HH:MM:SS.mmm (SRT comma accepted)": "时间格式应为 MM:SS.mmm 或 HH:MM:SS.mmm",
        "would create a negative timestamp; adjust the offset or anchors": "校时后时间为负，请减小提前量或调整锚点",
        "end must follow start; check for rounding collapse": "结束时间不能早于或等于开始时间，请核对锚点",
        "inline timestamps must increase strictly inside the cue": "逐字时间戳须在字幕区间内递增",
        "max CPS must be an integer from 1 to 1000": "--max-cps 必须是 1–1000 的整数",
        "max line units must be an integer from 1 to 1000": "--max-line-units 必须是 1–1000 的整数",
        "max lines must be an integer from 1 to 10": "--max-lines 必须是 1–10 的整数",
        "--report requires a new .json path": "--report 请指定新的 .json 文件",
        "directory contains no .srt or .vtt files": "此目录下没有 .srt 或 .vtt 文件，请检查子目录",
        "expected an .srt or .vtt file": "请选择 .srt 或 .vtt 字幕文件",
        "no subtitle cues found": "未找到字幕条目，请检查文件内容",
        "NUL character in input; use UTF-8, not UTF-16": "发现空字符，请将文件另存为 UTF-8 而非 UTF-16",
        "missing WEBVTT header": "缺少 WEBVTT 文件头",
        "WEBVTT header requires a blank separator before cues": "请在 WEBVTT 文件头和首条字幕间留一空行",
        "unexpected arrow; missing blank separator?": "出现多余的 -->，请检查字幕间是否漏了空行",
        "invalid inline timestamp": "逐字时间戳格式错误",
        "invalid SRT timing line": "SRT 时间行格式错误",
        "invalid VTT timing line": "WebVTT 时间行格式错误",
        "invalid SRT cue or identifier": "SRT 字幕或序号格式错误",
        "invalid VTT cue or identifier": "WebVTT 字幕或标识符格式错误",
    }
    return prefix + hints.get(message, message)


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
    if args.markdown:
        lines = [
            "# CaptionForge 字幕质量报告",
            "",
            f"- 输入数：{len(rows)}",
            f"- 发现问题：{count}",
            f"- 读取错误：{errors}",
            f"- 阅读速度阈值：{args.max_cps} CPS",
        ]
        if args.max_line_units is not None:
            lines.append(f"- 每行可见单位上限：{args.max_line_units}")
        if args.max_lines is not None:
            lines.append(f"- 每条字幕行数上限：{args.max_lines}")
        for row in rows:
            lines.extend(("", f"## {_markdown_cell(row.path)}", ""))
            if row.error is not None:
                lines.append(f"- 错误：{_markdown_cell(row.hint or row.error)}")
            elif row.findings:
                lines.extend(
                    (
                        "| 字幕 | 行 | 检查项 | 说明 |",
                        "| --- | ---: | --- | --- |",
                    )
                )
                for finding in row.findings:
                    lines.append(
                        f"| #{finding.cue} | {finding.line} | "
                        f"{_markdown_cell(finding.code)} | "
                        f"{_markdown_cell(_finding_zh(finding, args.max_cps))} |"
                    )
            else:
                lines.append(f"- {row.cues} 条字幕：未发现问题")
        sys.stdout.write("\n".join(lines) + "\n")
    elif not args.json and args.lang == "zh":
        for row in rows:
            if row.error is not None:
                print(f"{row.path}：读取失败：{row.hint or row.error}")
                continue
            print(f"{row.path}：{row.cues} 条字幕，{len(row.findings)} 项提示")
            for finding in row.findings:
                print(
                    f"  第 {finding.line} 行 · #{finding.cue} {finding.code}："
                    f"{_finding_zh(finding, args.max_cps)}"
                )
        print(f"共检查 {len(rows)} 个输入，{count} 项提示，{errors} 个读取错误")
    elif not args.json:
        for row in rows:
            if row.error is not None:
                print(f"{row.path}: ERROR: {row.error}")
            else:
                print(f"{row.path}: {row.cues} cues, {len(row.findings)} findings")
                for finding in row.findings:
                    print(f"  L{finding.line} #{finding.cue} {finding.code}: {finding.message}")
        print(f"{len(rows)} inputs, {count} findings, {errors} errors")
    return 2 if errors else int(bool(count))


def _markdown_cell(value: object) -> str:
    """Keep paths and parser messages inside a single printable Markdown cell."""
    text = str(value).replace("\r", " ").replace("\n", " ")
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("`", "\\`")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = _arguments().parse_args(argv)
    try:
        return _sync(args) if args.command == "sync" else _check(args)
    except (CaptionError, OSError, UnicodeError) as exc:
        message = _error_zh(exc) if args.lang == "zh" else str(exc)
        print(f"captionforge: {message}", file=sys.stderr)
        return 2
