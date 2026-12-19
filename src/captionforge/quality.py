"""Transparent, language-independent cue quality checks."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from html import unescape

from .document import Cue, Document
from .timeline import VTT_TOKEN, CaptionError

_TAG = re.compile(
    rf"<(?:/?(?:b|i|u|font|c|v|lang|ruby|rt|br)(?:[.\s/][^<>\n]*)?|{VTT_TOKEN})>",
    re.IGNORECASE,
)


def visible_units(text: str) -> int:
    """A reproducible approximation, not a grapheme segmenter or a font renderer."""
    clean = unicodedata.normalize("NFC", unescape(_TAG.sub("", text)))
    return sum(
        not ch.isspace() and unicodedata.category(ch) not in {"Mn", "Me", "Cc", "Cf"}
        for ch in clean
    )


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    cue: int
    line: int
    message: str
    other_cue: int | None = None
    overlap_ms: int | None = None
    units: int | None = None
    duration_ms: int | None = None
    cps: float | None = None
    text_line: int | None = None
    limit: int | None = None
    line_count: int | None = None

    def as_dict(self) -> dict[str, object]:
        return {key: value for key, value in asdict(self).items() if value is not None}


def validate_limit(max_cps: int) -> None:
    if type(max_cps) is not int or not 1 <= max_cps <= 1000:
        raise CaptionError("max CPS must be an integer from 1 to 1000")


def validate_layout_limits(max_line_units: int | None, max_lines: int | None) -> None:
    if max_line_units is not None and (type(max_line_units) is not int or not 1 <= max_line_units <= 1000):
        raise CaptionError("max line units must be an integer from 1 to 1000")
    if max_lines is not None and (type(max_lines) is not int or not 1 <= max_lines <= 10):
        raise CaptionError("max lines must be an integer from 1 to 10")


def diagnose(
    document: Document,
    max_cps: int = 17,
    *,
    max_line_units: int | None = None,
    max_lines: int | None = None,
) -> tuple[Finding, ...]:
    """Return findings in file order, with at most one overlap witness per cue."""
    validate_limit(max_cps)
    validate_layout_limits(max_line_units, max_lines)
    findings = []
    previous: Cue | None = None
    for cue in document.cues:
        number, line = cue.number, cue.line
        units = visible_units(cue.text)
        visible_lines = cue.text.splitlines() or [""]
        if max_lines is not None and len(visible_lines) > max_lines:
            findings.append(
                Finding(
                    "TOO_MANY_LINES", number, line,
                    f"{len(visible_lines)} text lines exceed {max_lines}",
                    line_count=len(visible_lines), limit=max_lines,
                )
            )
        if max_line_units is not None:
            widths = [visible_units(text) for text in visible_lines]
            for text_line, width in enumerate(widths, 1):
                if width > max_line_units:
                    findings.append(
                        Finding(
                            "LONG_LINE", number, line,
                            f"Text line {text_line} has {width} visible units (limit {max_line_units})",
                            units=width, text_line=text_line, limit=max_line_units,
                        )
                    )
        duration = cue.duration_ms
        if not units:
            findings.append(Finding("EMPTY_TEXT", number, line, "No visible text"))
        if previous and previous.start_ms > cue.start_ms:
            findings.append(
                Finding(
                    "OUT_OF_ORDER",
                    number,
                    line,
                    "Starts before the preceding cue",
                    other_cue=previous.number,
                )
            )
        if duration <= 0:
            findings.append(
                Finding(
                    "INVALID_DURATION",
                    number,
                    line,
                    "End must follow start",
                    duration_ms=duration,
                )
            )
        else:
            try:
                cue.validate_timing()
            except CaptionError as exc:
                findings.append(Finding("INVALID_INLINE", number, line, str(exc)))
            if units * 1000 > max_cps * duration:
                cps = units * 1000 / duration
                findings.append(
                    Finding(
                        "READING_SPEED",
                        number,
                        line,
                        f"{cps:.2f} CPS exceeds {max_cps} CPS",
                        units=units,
                        duration_ms=duration,
                        cps=round(cps, 3),
                    )
                )
        previous = cue

    # Retain the furthest end, not just the most recent cue: long, nested
    # captions can overlap many short cues that do not overlap each other.
    widest: Cue | None = None
    for cue in sorted(document.cues, key=lambda item: item.start_ms):
        if cue.duration_ms <= 0:
            continue
        if widest and cue.start_ms < widest.end_ms:
            overlap = min(widest.end_ms, cue.end_ms) - cue.start_ms
            findings.append(
                Finding(
                    "OVERLAP",
                    cue.number,
                    cue.line,
                    f"Overlaps cue {widest.number} by {overlap} ms",
                    other_cue=widest.number,
                    overlap_ms=overlap,
                )
            )
        if widest is None or cue.end_ms > widest.end_ms:
            widest = cue
    return tuple(sorted(findings, key=lambda finding: finding.cue))
