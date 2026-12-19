"""Integer-only subtitle time conversions. No floating-point drift."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Deliberate application bound, not a restriction of the underlying file formats.
MAX_MS = 100_000_000 * 3_600_000 - 1
VTT_TOKEN = r"(?:[0-9]{2,8}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}"
SRT_TOKEN = r"[0-9]{2,8}:[0-5][0-9]:[0-5][0-9][,.][0-9]{3}"


class CaptionError(ValueError):
    """An expected, user-correctable input or transformation error."""


def parse_time(token: str) -> int:
    """Parse a WebVTT or SRT timestamp into milliseconds."""
    if not re.fullmatch(rf"(?:{VTT_TOKEN}|{SRT_TOKEN})", token):
        raise CaptionError("expected MM:SS.mmm or HH:MM:SS.mmm (SRT comma accepted)")
    fields = token[:-4].split(":")
    hours, minutes, seconds = map(int, fields if len(fields) == 3 else ["0", *fields])
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + int(token[-3:])


def format_time(ms: int, like: str = "00:00:00.000") -> str:
    """Use a source timestamp's separator and width; expand if necessary."""
    if type(ms) is not int or not 0 <= ms <= MAX_MS:
        raise CaptionError("time out of range")
    parse_time(like)
    minutes, rest = divmod(ms, 60_000)
    hours, minutes = divmod(minutes, 60)
    seconds, fraction = divmod(rest, 1000)
    width = like.index(":") if like.count(":") == 2 else 0
    prefix = f"{hours:0{max(2, width)}d}:" if width or hours else ""
    return f"{prefix}{minutes:02d}:{seconds:02d}{like[-4]}{fraction:03d}"


def _valid_int(value: int) -> bool:
    return type(value) is int and 0 <= value <= MAX_MS


@dataclass(frozen=True, slots=True)
class Timeline:
    """Map milliseconds using a positive rational scale and one fixed point."""

    source_ms: int
    target_ms: int
    source_span: int = 1
    target_span: int = 1

    def __post_init__(self) -> None:
        if not all(_valid_int(n) for n in (self.source_ms, self.target_ms)):
            raise CaptionError("anchor times must be nonnegative integer milliseconds in range")
        if not all(_valid_int(n) and n > 0 for n in (self.source_span, self.target_span)):
            raise CaptionError("both pairs of anchors must increase strictly")

    @classmethod
    def shift(cls, milliseconds: int) -> Timeline:
        if type(milliseconds) is not int or abs(milliseconds) > MAX_MS:
            raise CaptionError("offset must be integer milliseconds in range")
        return cls(max(-milliseconds, 0), max(milliseconds, 0))

    @classmethod
    def anchors(cls, first: tuple[int, int], second: tuple[int, int]) -> Timeline:
        """Each anchor is (subtitle_ms, video_ms), in chronological order."""
        x1, y1 = first
        x2, y2 = second
        if not all(_valid_int(n) for n in (x1, x2, y1, y2)):
            raise CaptionError("anchor times must be nonnegative integer milliseconds in range")
        return cls(x1, y1, x2 - x1, y2 - y1)

    def map_ms(self, ms: int) -> int:
        """Round once, ties toward later time. Reject negative time *before* rounding."""
        if not _valid_int(ms):
            raise CaptionError("input time out of range")
        numerator = (ms - self.source_ms) * self.target_span + self.target_ms * self.source_span
        if numerator < 0:
            raise CaptionError(
                "would create a negative timestamp; adjust the offset or anchors"
            )
        if numerator > MAX_MS * self.source_span:
            raise CaptionError("output timestamp exceeds eight hour digits")
        return (numerator * 2 + self.source_span) // (2 * self.source_span)
