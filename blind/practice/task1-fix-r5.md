# 实践任务 1 文字与检查器不一致的修复（R5，任务 4c）

## 发现的不一致（R4 遗留）

- 任务文字（`task1.md`）：进行曲编制须包含“小号与行进打击声部”。
- 检查器（`tasks.json` march `required`）：只要求 `trumpet_Bb` 与 `trombone`——
  文字要求的行进打击没有对应检查项；反过来，检查器要求的长号在 R4 记录的
  文字描述里也没有出现。一份没有打击声部的进行曲能通过检查器，却违反文字；
  文字与检查器各多要求了一样东西。

## 核实经过（2026-12-08，公开来源）

行进乐队编制的权威共识（多源收敛）：

- 铜管核心为小号 + 长号（另有 mellophone、上低音号、苏萨号）；
  打击组（drumline / battery）核心为小军鼓 + tenor 鼓 + 低音鼓 + 钹。
- 来源：
  - royalregiment.org/marching-band-sections/ 与
    royalregiment.org/marching-band-instruments/
  - newworldencyclopedia.org/entry/Marching_band
    （"Brass sections usually include trumpets or cornets, mellophones,
    B-flat tenor trombones…"；
    "Marching percussion typically includes snare drums, tenor drums,
    bass drums, and cymbals"）
  - kidsclassicalmusic.com、cosmoshandpan.com（同上收敛）

## 决策：两边统一为并集，不删任何一方的要求

- 文字侧：进行曲要求保留小号、长号、行进打击；“行进打击声部”明确为
  （小军鼓）——因为检查器的乐器映射表里打击乐只有 `snare` 一个键
  （`check_score.py` `part_key`：`"snare drum": "snare", "snare": "snare"`，
  无 tenor / bass drum 键），文字若只写“行进打击”而不指明小军鼓，
  与检查器的“必须有 snare”仍有歧义。
- 检查器侧：`tasks.json` march `required` 由
  `["trumpet_Bb", "trombone"]` 改为 `["trumpet_Bb", "trombone", "snare"]`。
- 摇篮曲侧不动：文字与检查器本来就一致（要求长笛/小提琴/大提琴，
  禁用小号/小军鼓/长号）。

## 现状说明

- 本文件编写时查到的 `task1.md` 已写“小号、长号与行进打击声部”
  （长号已在文字里），与 R4 记录“文字只写小号与行进打击”不符——
  无 git 历史可查何人何时补的长号；本次只改了“（小军鼓）”三字，
  其余文字未动。真正的新改动在检查器侧（加 `snare`）。
- 8 份进行曲输出事前已全含小军鼓（7 组 live-answers + 参考答案
  `task1_correct_march.musicxml`，grep 各 1 处），收紧检查器不淘汰
  任何已有输出——这也是选并集而非删要求的证据。

## 验证（改后重跑，2026-12-08）

`python3 blind/practice/check_score.py --score <file> --task task1 --variant march`
8 份进行曲全部检查通过（含 `required_instruments`）；摇篮曲侧未改，
同步重跑确认无影响。命令与结果见 R5 记录任务 4c 节。
