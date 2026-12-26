> **Development has moved.** [Open the maintained project](https://github.com/duyuuu2159/opensource-lab/tree/main/kits/captionforge). This repository preserves the original versions and history.

# CaptionForge

[简体中文](README.zh-CN.md) · [Report format](docs/report.md) · [MIT](LICENSE)

**Fix a drifting subtitle track without rebuilding the subtitle file.** Mark the same two
sounds in the subtitles and the edited video. CaptionForge moves every cue and WebVTT
karaoke marker, leaving the rest of the file alone. Then check the result for overlaps,
empty lines, bad timing and hurried reading.

Python 3.10+ · CLI + typed library · No runtime dependencies · Local files only

CLI text now defaults to Simplified Chinese. Use `captionforge check --lang en`
or `captionforge sync --lang en` for English. JSON and the Python API are unchanged.
The Chinese text and Markdown reports include the minimum extra milliseconds needed
to stay within the selected reading speed, not an automatic timing edit.

## Try an interview

From the repository root, install into your Python environment. The last command runs a
self-checking demo that writes only inside a temporary directory.

```sh
python -m pip install . --no-deps
captionforge check examples/interview.srt examples/karaoke.vtt
python scripts/demo.py
```

If you already have a wheel, use `python -m pip install --no-index --no-deps --find-links dist captionforge`
instead. `python -m captionforge` works in place of `captionforge` after installation.

The first clap is **1 second late** in the edited video. The second clap is **3 seconds
late**. A single offset cannot line up both. Pass two `SUBTITLE=VIDEO` anchors in order:

```sh
captionforge sync examples/interview.srt --anchor 00:11.000=00:12.000 --anchor 10:11.000=10:14.000 --dry-run
captionforge sync examples/interview.srt --anchor 00:11.000=00:12.000 --anchor 10:11.000=10:14.000 -o aligned.srt
```

| Event | Original | Aligned |
| --- | ---: | ---: |
| Intro, before first anchor | 00:01.000 | 00:01.967 |
| First clap | 00:11.000 | 00:12.000 |
| Last clap | 10:11.000 | 10:14.000 |

For a track that is late by a **constant** 125 ms, move it earlier:

```sh
captionforge sync examples/karaoke.vtt --shift-ms -125 -o earlier.vtt
```

Use a positive shift to move cues later. Output must be a **new** path with the same
extension. No in-place edits or force switch. Keep the source: two-anchor scaling rounds to
whole milliseconds and may not be exactly invertible. Fixed shifts preserve times exactly,
although a short timestamp that expands past one hour will retain its hour field on return.

## Review before publishing

```sh
captionforge check examples --max-cps 17 --report review.json
captionforge check examples/review.srt --json
captionforge check examples/review.srt --markdown
```

For broadcast-style layout checks, add a visible-character budget per physical line
and a maximum number of lines per cue:

```sh
captionforge check examples --max-line-units 42 --max-lines 2 --json
```

`LONG_LINE` findings report `text_line`, `units`, and `limit`; `TOO_MANY_LINES`
reports `line_count` and `limit`. Both limits are opt-in. Use `--markdown --report layout.json`
in place of `--json` to see the Chinese table and save the same JSON in a new file.

Both examples intentionally exit **1**. The fixture has four findings: a fast Chinese
subtitle, a markup-only cue, and two overlaps with the same long opening caption. The
overlap sweep keeps the furthest active end; it catches nested cues even when the two
shorter cues do not intersect. Only one overlap witness is shown per later-starting cue.
Overlapping speakers may be intentional. Review the report rather than trimming blindly.

- **0**: clean check, successful preview or successful export.
- **1**: at least one quality finding, no input errors.
- **2**: argument, file, parsing or transform error. A batch continues after a bad file.
- Directories are scanned one level deep. Multiple input paths are processed in order.
  `--json` prints JSON, while `--markdown` prints a Chinese sharing-friendly table; the two
  formats are mutually exclusive. `--report` writes a **new** JSON file. Reports list file paths and
  diagnostic metrics but omit cue text and identifiers. See the [schema notes](docs/report.md).

## Library

```python
from captionforge import Timeline, diagnose, load, save

source = load("examples/interview.srt")
aligned = source.retime(Timeline.anchors((11_000, 12_000), (611_000, 614_000)))
for issue in diagnose(aligned, max_cps=17):
    print(issue.code, issue.line, issue.message)
save(aligned, "interview.final.srt")
```

Use `parse(text, "vtt")` for strings, `Timeline.shift(-125)` for a constant offset.
Documents and cues are immutable. Catch `CaptionError` for unsupported inputs and invalid
transforms, and `OSError` for filesystem failures.

## Guarantees and boundaries

- **Math:** `y = y₁ + (x − x₁) × (y₂ − y₁) / (x₂ − x₁)` across the entire timeline,
  including outside the two anchors. Exact integer arithmetic, then one rounding step
  (ties to the later millisecond). Both anchor pairs must increase. Negative timestamps,
  collapsed cue durations and inline markers outside their cue abort sync before saving.
  No cut detection, piecewise repair, frame-rate inference or media decoding.
- **Input:** UTF-8 with optional BOM. Blank or space/tab-only lines separate blocks.
  SRT accepts optional numeric IDs and `HH:MM:SS,mmm` or dot milliseconds. WebVTT needs
  a `WEBVTT` header followed by a separator; accepts `MM:SS.mmm` or `HH:MM:SS.mmm`.
  Hours have 2–8 digits. A file needs at least one cue. Not a complete standards validator.
- **Preservation:** only timestamp spans change. Identifiers, mixed line endings, spacing,
  text, timing suffixes and WebVTT `NOTE`, `STYLE` and `REGION` blocks are preserved.
  Cue settings and CSS are not interpreted. WebVTT `<00:02.000>` markers are mapped too.
  Reserved metadata starts are not supported as cue IDs. Segmented WebVTT with
  `X-TIMESTAMP-MAP`, UTF-16, format conversion, ASS and TTML are unsupported.
- **Safety:** outputs are staged beside the destination, flushed, then published without
  replacing an existing path. This uses Windows rename or POSIX hard links. Unsupported
  filesystems fail rather than falling back to a destructive write. Use a writable folder.

## Development

```sh
python -m pip install -e . --no-deps
python -m unittest discover -v
python -m pip install build
python -m build
```

The tests include randomized timeline and overlap checks, mixed newlines, malformed inputs,
interrupted writes, and concurrent no-clobber exports. CI builds the distribution and tests
its installed wheel on Linux and Windows. Contributions should include a small reproducible
caption and a regression test; use synthetic dialogue, not private transcripts.
