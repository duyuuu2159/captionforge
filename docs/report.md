# Report v1 · JSON 报告

`captionforge check examples/review.srt --json` returns the same structured data as
`--report new.json`. The former prints UTF-8 JSON to stdout, the latter creates a file.
The example deliberately returns 1. The following is an example of one finding, not an
entire report:

```json
{
  "code": "OVERLAP",
  "cue": 3,
  "line": 10,
  "message": "Overlaps cue 1 by 1000 ms",
  "other_cue": 1,
  "overlap_ms": 1000
}
```

- `schema_version` is `1`. `max_cps` is the requested integer limit (1–1000).
- `summary.inputs` counts result rows. `summary.findings` totals all quality findings.
  `summary.errors` counts failed inputs. An empty or unreadable directory gets an error row.
- `files[]` follows argument order; each directory expands to sorted subtitle paths.
  Each row has `path`, `cues`, `findings` and `error` (a string on failure, otherwise null).
- Use `code`, not the human-readable `message`, for program logic. `cue` is one-based
  file order, not the optional subtitle ID. `line` points to the timing line. Both remain
  meaningful even with duplicated IDs. No transcript or cue identifier is exported.
  File paths and OS error messages can still be sensitive.

| Code | Meaning / 含义 | Extra fields |
| --- | --- | --- |
| EMPTY_TEXT | No visible units / 空字幕 | — |
| INVALID_DURATION | End not after start / 非正时长 | duration_ms |
| INVALID_INLINE | Marker not increasing inside cue / 内嵌时间异常 | — |
| OUT_OF_ORDER | Starts earlier than previous cue / 开始时间乱序 | other_cue |
| OVERLAP | Intersects a prior interval / 时间重叠 | other_cue, overlap_ms |
| READING_SPEED | Above selected reading rate / 阅读速度过快 | units, duration_ms, cps |
| LONG_LINE | A physical text line exceeds the selected visible-unit budget / 单行超过可见单位上限 | text_line, units, limit |
| TOO_MANY_LINES | Cue has more physical text lines than allowed / 字幕行数超过上限 | line_count, limit |

Intervals are half-open; touching endpoints do not overlap. Invalid durations are excluded
from overlap and speed checks. Sorting by start time is stable. We cite one earlier interval
with the furthest end, rather than enumerating every overlapping pair.

Reading speed uses a heuristic. Strip common cue tags and timestamp markers, unescape HTML
entities, normalize to NFC, and count non-whitespace Unicode code points except categories
Mn, Me, Cc and Cf. Punctuation counts. Each ordinary Chinese character counts as one unit.
Joined emoji may count as multiple units. This is not grapheme segmentation or a
language-specific reading recommendation. Compare `units × 1000 > max_cps × duration_ms`
before rounding the displayed CPS.

Layout limits are opt-in. `--max-line-units N` checks each non-empty physical text line
after the same visible-unit normalization used for reading speed. `--max-lines N` counts
non-empty physical text lines in each cue. A cue can therefore have both a `LONG_LINE`
and a `TOO_MANY_LINES` finding. Both limits are validated before scanning and are included
in JSON rows as `limit` (the requested threshold), while `text_line` and `line_count`
identify the observed line and count.

字幕和行号从 1 开始，`cue` 是文件顺序而非字幕自带的编号。相邻边界相等不算重叠；
每条字幕只列出一个结束最晚的重叠对象。阅读速度忽略常用标签、空白和部分不可见字符，
中文单字和标点各算一个单位，组合表情可能计为多个单位。此数值仅用于筛选待复核片段。
报告不含对白，但路径和系统错误仍可能透露个人信息，分享前请检查。
