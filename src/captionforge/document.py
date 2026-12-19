"""Token-preserving SRT and WebVTT parser. Only timestamp spans are replaced."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .timeline import SRT_TOKEN, VTT_TOKEN, CaptionError, Timeline, format_time, parse_time


@dataclass(frozen=True, slots=True)
class _Token:
    start: int  # Absolute character offset in the original UTF-8 decoded document
    end: int
    ms: int


@dataclass(frozen=True, slots=True)
class Cue:
    number: int  # One-based file order; IDs need not be numeric or unique
    line: int
    identifier: str | None
    text: str
    _tokens: tuple[_Token, ...]  # File order: start, end, optional inline timestamps

    @property
    def start_ms(self) -> int:
        return self._tokens[0].ms

    @property
    def end_ms(self) -> int:
        return self._tokens[1].ms

    @property
    def inline_ms(self) -> tuple[int, ...]:
        return tuple(t.ms for t in self._tokens[2:])

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def validate_timing(self) -> None:
        if self.duration_ms <= 0:
            raise CaptionError("end must follow start; check for rounding collapse")
        previous = self.start_ms
        for ms in self.inline_ms:
            if not previous < ms < self.end_ms:
                raise CaptionError("inline timestamps must increase strictly inside the cue")
            previous = ms


@dataclass(frozen=True, slots=True)
class Document:
    source: str
    kind: str
    cues: tuple[Cue, ...]

    def retime(self, timeline: Timeline) -> Document:
        """Validate both sides of the transform before returning a new immutable document."""
        parts: list[str] = []
        cursor = 0
        for cue in self.cues:
            try:
                cue.validate_timing()
                for token in cue._tokens:
                    parts.append(self.source[cursor : token.start])
                    original = self.source[token.start : token.end]
                    parts.append(format_time(timeline.map_ms(token.ms), original))
                    cursor = token.end
            except CaptionError as exc:
                raise CaptionError(f"cue {cue.number}, line {cue.line}: {exc}") from exc
        parts.append(self.source[cursor:])
        result = parse("".join(parts), self.kind)
        for cue in result.cues:
            try:
                cue.validate_timing()
            except CaptionError as exc:
                raise CaptionError(f"cue {cue.number}, line {cue.line}: {exc}") from exc
        return result


@dataclass(frozen=True, slots=True)
class _Line:
    number: int
    start: int
    body: str


def _blocks(source: str) -> Iterator[list[_Line]]:
    """Keep source offsets exact even with a BOM, mixed newlines, or no final LF."""
    cursor = int(source.startswith("\ufeff"))
    group: list[_Line] = []
    for number, match in enumerate(re.compile(r"\r\n?|\n|\Z").finditer(source, cursor), 1):
        body = source[cursor : match.start()]
        if body.strip(" \t"):
            group.append(_Line(number, cursor, body))
        elif group:
            yield group
            group = []
        cursor = match.end()
    if group:
        yield group


def _timing(pattern: str) -> re.Pattern[str]:
    return re.compile(
        rf"[ \t]*(?P<start>{pattern})[ \t]+-->[ \t]+(?P<end>{pattern})(?:[ \t]+.*)?"
    )


_TIMING = {"srt": _timing(SRT_TOKEN), "vtt": _timing(VTT_TOKEN)}
_INLINE = re.compile(rf"<(?P<time>{VTT_TOKEN})>|<[0-9]+:")


def _token(line: _Line, match: re.Match[str], name: str) -> _Token:
    left, right = match.span(name)
    return _Token(line.start + left, line.start + right, parse_time(match[name]))


def _cue(block: list[_Line], kind: str, number: int) -> Cue:
    header = block[0]
    has_id = "-->" not in header.body
    if has_id and (
        len(block) < 2
        or (kind == "srt" and not re.fullmatch(r"[ \t]*[0-9]+[ \t]*", header.body))
    ):
        raise CaptionError(f"line {header.number}: invalid {kind.upper()} cue or identifier")
    timing = block[int(has_id)]
    match = _TIMING[kind].fullmatch(timing.body)
    if match is None or timing.body.count("-->") != 1:
        raise CaptionError(f"line {timing.number}: invalid {kind.upper()} timing line")
    tokens = [_token(timing, match, field) for field in ("start", "end")]
    payload = block[int(has_id) + 1 :]
    for line in payload:
        if "-->" in line.body and (kind == "vtt" or re.match(r"[ \t]*[0-9]+:", line.body)):
            raise CaptionError(
                f"line {line.number}: unexpected arrow; missing blank separator?"
            )
        if kind == "vtt":
            for inline in _INLINE.finditer(line.body):
                if inline["time"] is None:
                    raise CaptionError(f"line {line.number}: invalid inline timestamp")
                tokens.append(_token(line, inline, "time"))
    return Cue(
        number,
        timing.number,
        header.body if has_id else None,
        "\n".join(line.body for line in payload),
        tuple(tokens),
    )


def parse(source: str, kind: str) -> Document:
    """Parse a Unicode document. For byte-exact round trips, use load() or decode UTF-8."""
    if kind not in _TIMING:
        raise CaptionError("expected 'srt' or 'vtt'")
    if "\0" in source:
        raise CaptionError("NUL character in input; use UTF-8, not UTF-16")
    blocks = _blocks(source)
    if kind == "vtt":
        header = next(blocks, [])
        if (
            not header
            or header[0].number != 1
            or not re.fullmatch(r"WEBVTT(?:[ \t].*)?", header[0].body)
        ):
            raise CaptionError("line 1: missing WEBVTT header")
        if any("-->" in line.body for line in header):
            raise CaptionError("WEBVTT header requires a blank separator before cues")
        if any("X-TIMESTAMP-MAP" in line.body.upper() for line in header):
            raise CaptionError("segmented WebVTT with X-TIMESTAMP-MAP is not supported")
    cues: list[Cue] = []
    for block in blocks:
        first = block[0]
        if kind == "vtt" and (
            re.fullmatch(r"NOTE(?:[ \t].*)?", first.body)
            or first.body.rstrip(" \t") in {"STYLE", "REGION"}
        ):
            if any("-->" in line.body for line in block):
                raise CaptionError(f"line {first.number}: unexpected arrow in metadata block")
            continue
        cues.append(_cue(block, kind, len(cues) + 1))
    if not cues:
        raise CaptionError("no subtitle cues found")
    return Document(source, kind, tuple(cues))


def load(path: Path | str) -> Document:
    """Read a UTF-8 .srt or .vtt file without universal-newline translation."""
    file = Path(path)
    kind = file.suffix.lower().lstrip(".")
    if kind not in _TIMING:
        raise CaptionError("expected an .srt or .vtt file")
    try:
        source = file.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CaptionError(f"invalid UTF-8 at byte {exc.start}") from exc
    return parse(source, kind)
