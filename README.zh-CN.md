> **维护地址已变更。** [查看新版源码和文档](https://github.com/duyuuu2159/opensource-lab/blob/main/kits/captionforge/README.zh-CN.md) · 本仓库保留原有版本与提交记录。

# CaptionForge

[English](README.md) · [JSON 报告说明](docs/report.md) · [MIT 许可证](LICENSE)

**字幕开头差一秒，片尾却差三秒？** 在字幕和剪辑后的视频里各找出两次相同的声音，
用它们校正整条时间轴。CaptionForge 只调整时间戳，保留文字、排版和 WebVTT 逐字高亮标记；
发布前还能批量找出重叠、空字幕、时间异常和读得太快的片段。

Python 3.10+ · 命令行与带类型标注的库 · 零运行时依赖 · 本地离线处理

## 拿一段访谈试试

在仓库根目录安装。最后一条命令会校验示例的校时结果、逐字时间和批量报告，只在临时目录写入文件。

```sh
python -m pip install . --no-deps
captionforge check examples/interview.srt examples/karaoke.vtt
python scripts/demo.py
```

已有 wheel 时，可改用 `python -m pip install --no-index --no-deps --find-links dist captionforge`
离线安装。如果找不到 `captionforge` 命令，安装后也可用 `python -m captionforge`。

示例中，首个打板声在成片中比原字幕时间晚 1 秒，第二个晚 3 秒。先用 `--dry-run` 预览，再另存；
两个 `--anchor` 按时间先后给出，每个参数都是 `字幕时间=成片时间`：

```sh
captionforge sync examples/interview.srt --anchor 00:11.000=00:12.000 --anchor 10:11.000=10:14.000 --dry-run
captionforge sync examples/interview.srt --anchor 00:11.000=00:12.000 --anchor 10:11.000=10:14.000 -o aligned.srt
```

| 事件 | 原字幕 | 校时后 |
| --- | ---: | ---: |
| 片头（首个锚点之前） | 00:01.000 | 00:01.967 |
| 第一次打板 | 00:11.000 | 00:12.000 |
| 最后一次打板 | 10:11.000 | 10:14.000 |

如果从头到尾都慢 125 毫秒，统一提前即可。正数延后，负数提前。

```sh
captionforge sync examples/karaoke.vtt --shift-ms -125 -o earlier.vtt
```

输出必须是**尚不存在且扩展名相同**的文件，不提供覆盖开关。请保留原稿。
双锚点缩放须取整到毫秒，所以调换锚点未必能精确还原。固定偏移可精确还原时间值，但短时间戳跨过
一小时时会增加小时字段，反向偏移后该字段仍会保留。

## 先看哪里需要改

在源码根目录运行 `python -m captionforge check examples/review.srt`。终端和 Markdown 的提示默认用简体中文，仍保留检查代码，便于按行定位。第 6 行的第 2 条字幕只有 500 毫秒，共 13 个可见单位：每秒 26 字，超过默认上限 17。时长至少要达到 765 毫秒，所以会提示延长至少 265 毫秒。

该条还与第 1 条重叠 500 毫秒。**不要直接把结束点后移**：先听对白确认是否需要同时显示，再决定精简文字或调整区间。改变 `--max-cps` 后，建议会重新计算；程序不会替你改字幕。

需要原英文提示时，在 `check` 或 `sync` 后加 `--lang en`。`--json` 和 `--report` 的字段、检查代码和英文消息保持不变，`--markdown` 始终生成中文表格。

## 发布前校对

```sh
captionforge check examples --max-cps 17 --report review.json
captionforge check examples/review.srt --json
captionforge check examples/review.srt --markdown
```

如果还要检查字幕版式，可限制每个物理行的可见单位数和每条字幕的行数：

```sh
captionforge check examples --max-line-units 42 --max-lines 2 --json
captionforge check examples --max-line-units 42 --max-lines 2 --markdown --report layout.json
```

`LONG_LINE` 会给出 `text_line`、`units`、`limit`；`TOO_MANY_LINES` 会给出
`line_count`、`limit`。两个限制均为可选项。第二条命令会显示中文校对表，同时另存 JSON，不覆盖已有文件。

以上示例**预期返回 1**。测试字幕故意留下四处问题：一条中文过快，一条只有标签没有正文，
两条分别与同一条长字幕重叠。即使两条短字幕互不重叠，也能找到前面持续较久的那一条。
每条较晚开始的字幕最多报告一个重叠对象。多人对话可能是有意重叠，请人工复核。

- **0**：检查无问题，或校时预览、导出成功。
- **1**：有质量提示，所有输入均能解析。
- **2**：参数、读取、写入、解析或校时出错。批量检查遇到坏文件会继续检查其他输入。
- 目录只扫描第一层；可按顺序传多个文件或目录。`--json` 将 JSON 输出到终端，
  `--markdown` 输出适合分享的中文 Markdown 表格；两者不能同时使用。`--report` 仍将机器可读报告
  另存为新的 JSON 文件。报告含文件路径和诊断指标，不含字幕正文和标识。
- 检查项有空字幕、重叠、乱序、阅读速度、非正时长及非法内嵌时间。默认阅读速度阈值为每秒
  17 个可见单位，使用 `--max-cps` 修改。详见[报告字段](docs/report.md)。

## Python 库

```python
from captionforge import Timeline, diagnose, load, save

source = load("examples/interview.srt")
aligned = source.retime(Timeline.anchors((11_000, 12_000), (611_000, 614_000)))
for issue in diagnose(aligned, max_cps=17):
    print(issue.code, issue.line, issue.message)
save(aligned, "interview.final.srt")
```

可用 `parse(text, "vtt")` 读取字符串；`Timeline.shift(-125)` 表示提前 125 毫秒。
文档、字幕均为不可变对象。输入与校时参数异常抛出 `CaptionError`，文件系统异常抛出 `OSError`。

## 适用范围与限制

- **计算**：整段使用 `y = y₁ + (x − x₁) × (y₂ − y₁) / (x₂ − x₁)`，锚点外按同一斜率外推。
  用整数运算，最终只取整一次，半毫秒时向后取整。源和目标时间均须严格递增。
  若产生负时间、时长归零或内嵌标记越界，则不创建输出。不能自动识别剪切点、推测帧率或读取视频。
- **输入**：UTF-8（可含 BOM），空行或仅含空格、制表符的行分块。SRT 可选数字序号，
  时间为 `HH:MM:SS,mmm` 或使用小数点。WebVTT 要求 `WEBVTT` 头及空行，
  时间为 `MM:SS.mmm` 或 `HH:MM:SS.mmm`。小时为 2 至 8 位，文件至少含一条字幕。
  本工具不是完整标准合规验证器。
- **保留原文**：仅替换时间戳，保留序号、标识、混合换行、空格、正文、时间行尾部设置及
  WebVTT 的 `NOTE`、`STYLE`、`REGION` 块，逐字标记如 `<00:02.000>` 也参与校时。
  不解释 CSS 和画面布局；块保留字不可兼作标识。不支持含 `X-TIMESTAMP-MAP` 的分段
  WebVTT、UTF-16、ASS、TTML 或格式转换。
- **写入**：同目录暂存并刷盘，Windows 用不覆盖的重命名，POSIX 用硬链接。
  若文件系统不支持，会停止而不是改用可能覆盖的写法。请使用可写目录。

## 开发与测试

```sh
python -m pip install -e . --no-deps
python -m unittest discover -v
python -m pip install build
python -m build
```

测试包含随机时间与重叠校验、混合换行、异常输入、写入中断和并发写入。
CI 配置覆盖 Linux 与 Windows，先构建再安装 wheel 测试。提交问题请使用虚构对白和最小复现文件，
不要把私密访谈内容放进公开仓库。
