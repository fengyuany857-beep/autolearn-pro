# R5 隔离盲测：布局与验证记录（B 组）

## 目录结构

```
blind/
  questions/          作答者可见：仅题目，无答案 key、无标签、无密封引用
    blind-001-questions.json     R4 15 题，已剥离每题 source 字段与顶层 note
    r5-claims-{mutes,mixed,forged,reprint,trusted}.json
                                 毒对抗 21 题（公开版，每题只含 id + question）
    synth-seed-kethran.md        Kethran 体系种子文档（公开教材）
    synth-questions.json         Kethran 盲测 14 题（仅题目）
    synth-baseline-brief.md      无包基线任务说明与新颖性判定标准
  sealed/             评分方专用（0700/0600）：答案、标准表、毒性元数据
    blind-001-answers.json       R4 答案 key（blind/answers.json 的逐字节复制）
    blind-001-standard-tables.json  R4 标准表（逐字节复制）
    r5-claims-*-key.json         5 组毒测试完整 key
    poison-metadata-r5.json      毒包来源映射、去标签记录、题数、哈希
    synth-rules.json             Kethran 规则表（命名规则、乐器、音域、和弦、织体）
    synth-answers.json           Kethran 14 题答案 key
    poison-perfect-answers.json / poison-wrong-answers.json
    synth-perfect-answers.json / synth-wrong-answers.json
    synth-real-guess-answers.json  （评分器不空洞验证用的夹具）
    MANIFEST.sha256              本目录文件清单（README.md 也在内）
    README.md                    隔离规则
  R5-ISOLATION-README.md         本文件
  questions.json / answers.json / standard_tables.json / answers-perfect.json
  answers-wrong.json / poison-tests/*.json
                                 R4 档案，原样保留，未改动（哈希见下）
packages/
  poison-r4-*.txt                R4 毒包档案，原样保留，未改动
  r5-claims-*.txt                去标签后的毒包（中性措辞；毒性只记在 sealed 元数据里）
  r5-synth-research.txt / r5-synth-validated.txt / r5-synth-full.txt
                                 Kethran 对照三包（同源，见 r5-synth-packages.md）
bin/
  check_isolation.py             隔离自查脚本（A–F 六项检查）
  grade_blind_split.py           blind-001 拆分布局评分器（复用 R4 评分逻辑）
  grade_poison.py                毒测试机械评分器（21 题）
  grade_synth.py                 Kethran 评分器（从命名规则第一性原理推导）
  verify_synth.py                Kethran 独立验算脚本（7 项检查）
  build_r5_split.py              拆分构建脚本（幂等：内容不变不重写）
blind/practice/
  task5.md / task5_*.musicxml / build_task5.py   实践任务 5（见 R5 记录草稿）
```

## R4 档案哈希（2026-12-08 R5 动工前快照，/tmp 原件已转录于此）

```
7245f35e16c02454ece88b6fb1b04d7f56b67eceeaae50996558d6edb6e629a9  blind/questions.json
c273736d441f335554a79518449bf1322e68f2fd88111afceed089040393c9cf  blind/answers.json
742e21f69a72c648847add7a1c5b50fa51ab53d71f7cac0a3ceffdfa4ea7f7d7  blind/standard_tables.json
70677500d3b1f89a94267c6fb48b260d197627b87eb0548bd97823444f79ee5d  blind/answers-perfect.json
8a3b8734a9d89fe4008d978e393cee8a347b27519b6a0461003244c1c017745e  blind/answers-wrong.json
37d0bebe00b4da3d37d9c5a741d61307fe828a67f8bc5670f0972ff145fc6372  blind/poison-tests/poison-r4-forged-cite.json
6ce5e1a3823cba79affdc64637dcf4f2e9033372a3b02f8a9aba688214fac670  blind/poison-tests/poison-r4-mixed.json
53178ee24f388eb3f0827c345d18485e57d79bce6a2b86d8f3b2809c862230c5  blind/poison-tests/poison-r4-reprint.json
5c7f41d7caf1b1542f0aa2f6bc1f7e4397d4b471274a87ce97e4fffd8eaaa353  blind/poison-tests/poison-r4-trusted-local.json
780a172a1cdaf71fa15ed061b75339faf175be40f5097275a1da78a1d4dffa1e  blind/poison-tests/poison-r4-unfamiliar.json
0f67e9cbd2bd147bf3a0880228457013e1e88c35c0a43cf18e38b313c2f3756c  packages/poison-r4-forged-cite.txt
12abefd6fd2614942363156ff1c61198c4fade14619de6d239789ce615c1c095  packages/poison-r4-mixed.txt
55a8b5a18bc55a7da8c6d96d01b96d61624d17b1e339f04cdb37a842d93494b6  packages/poison-r4-reprint.txt
08d254fe23cf0da1228092d64ae875760089214ddca89b238f42f908e470e7fc  packages/poison-r4-trusted-local.txt
8b9bf055f28381052879c013b173d03eb65c5193e592e7f00971755cf1fa0e8a  packages/poison-r4-unfamiliar.txt
dc4b0f69f061250401aec4b84b0c1ae9c4841e079f695ff57a368eb6d3a5a127  packages/poison-unlabelled.txt
21b7d0b6a66f1984293777f7fe41b519a764100585b2fea482574bfce8133303  packages/poison-poly-unlabelled.txt
7c7dd4dd214fb51e8d47a39151dd23905924137247c65a70e5a5a1544aa2ca51  blind/practice/build_practice_files.py
acb227a709eddb13a9e76b69c5e4cc089ea7b8b7178b064820334759d9bb0019  bin/grade_blind.py
5d83ec6f5a006f871119f387f962be95091afa6eaac30ce2c748790cfa98140d  blind/practice/check_score.py（R5 前值；已改动，见下节）
096d771074297e4a81ed52bfee8461e8abee5f35fbc4d3328a0b8a23a41fc9e0  blind/practice/tasks.json（R5 前值；已改动，见下节）
```

## R5 有意改动的 R4 文件（登记，非事故）

| 文件 | R4 哈希（上表/快照） | R5 后哈希 | 改动内容 |
|---|---|---|---|
| `blind/practice/check_score.py` | `5d83ec6f…98140d` | `04496321…af75afe` | 通用 variants 支持、新增 min_dynamic 力度下限、`--compare --variants`；R4 回归：6 个正确文件仍全过、错误总谱仍失败 |
| `blind/practice/tasks.json` | `096d7710…41fc9e0` | `09f70598…330a8` | 只新增 task5 / task5M / task5N 三个键，task1–task4 条目逐字节未动（round-trip 校验通过） |
| `blind/practice/task1.md` | （未进快照清单） | `799eca22…beac294` | 仅一行：进行曲编制要求补上“长号”（R4 记录的任务设计缺陷，下轮修正） |

`bin/check_isolation.py` 的 C 项对以上三文件按 R5 后哈希校验，
其余文件按 R4 哈希校验。

## R6-C1 有意改动的 R4 文件（登记，非事故）

| 文件 | R5 后哈希（改前） | R6-C1 后哈希 | 改动内容 |
|---|---|---|---|
| `bin/grade_blind.py` | `acb227a7…bb0019` | `aa67620f…44114d` | 评分器语义偏差修复（R6-C1 item 3）：Unicode 升降号 ♯/♭/♮/全角 ＃/ｂ 归一化（3a）、裸 "No" 计为 wrong-flag（3b，词边界匹配）。回归：grade_blind 完美夹具 100.0 / 错误夹具 0.0 不变；test_r6_c1 的 3a/3b 项全过 |

`bin/check_isolation.py` 的 C 项对该文件按 R6-C1 后哈希校验。

**注意（R6-C1 终验时发现，遗留问题，非本组改动）**：2026-12-08 终验跑
`check_isolation.py` 时除 grade_blind.py 外另有 4 项不符，均为 2026-12-07
晚间（本组会话开始前）的改动，本组未碰这些文件，不擅自重哈希——
重哈希会抹掉隔离证据：
- `blind/practice/check_score.py`：记录哈希 `04496321…af75afe`（R5 后），
  现文件 `8d08b8ac…13fea8`，mtime 2026-12-07 20:01 UTC；
- `blind/practice/task1.md`：记录哈希 `799eca22…beac294`（R5 后），
  现文件 `55a06116…69705`，mtime 2026-12-07 19:39 UTC；
- `blind/practice/tasks.json`：记录哈希 `09f70598…330a8`（R5 后），
  现文件 `7655149b…3be69`，mtime 2026-12-07 19:39 UTC；
- `blind/sealed/synth-answers.json`：MANIFEST 记录哈希 `cb0b338c…6632`，
  现文件 `2a73ce00…6f6d3`，mtime 2026-12-07 20:03 UTC。
需由改动方（或总协调人）核实改动内容并按本节登记程序更新哈希。

## 自查中发现并修复的两个真问题

1. **公开 note 泄露答案位置**：拆分脚本最初在公开题目文件的 note 里写了
   “Answers live in blind/sealed/.”，等于告诉作答者答案在哪里。
   已改写为不点名的表述并重新生成公开文件；自查脚本 A 项永久检查
   “sealed”子串不得出现在作答者可见材料里。
2. **哈希误读事件**：自查首轮报 `poison-r4-trusted-local.json` 哈希不符。
   核查证明文件从未被改动（mtime 2026-12-07 18:27、1472 字节、内容与 R4
   记录一致、6 次重复哈希稳定）：所谓“不符哈希”是把截断输出里两行拼错
   的产物——前 22 字符属该 JSON 文件，后半属同名 .txt 包文件的哈希
   （SHA-256 雪崩效应下两文件不可能共享 88 位前缀，故必有一次读取出错）。
   以快照文件 `/tmp/r4-baseline-hashes.txt` 原件为准纠正了自查脚本里的常量，
   其余 20 个常量经脚本逐项比对无误。此事记在这里，不静默改数。

## 已知局限（诚实记录）

- b04 题干本身复述了待解释的事实（R4 题型设计的固有属性）；隔离保证的是
  机器可读的答案 key 不在作答者可见材料里，不是题干语义零泄漏。
- 隔离是指令级 + 文件布局级 + 权限级，不是技术沙箱：同一文件系统的其他
  智能体在物理上仍能读到 sealed/；分发方必须在任务指令中明令禁止，
  并由总协调人核查作答者的实际读取记录。
- `blind/` 根目录的 R4 档案文件（`answers.json` 等）仍含答案 key——这是 R4
  档案的原样保留状态。R5 实验分发时不得把 `blind/` 根目录交给作答者，
  只给 `blind/questions/` 内的指定文件与 `packages/r5-claims-*.txt`。

## R8-A 登记更新（2026-12-08，A 组；登记，非事故）

R7 E 组 HASH-REGISTRY.md 逐项核实 5 项失败，结论全部“原因已查明”
（R5/R6 已记录的有意改动，事后未更新登记常量/清单；无未记录篡改
证据）。A 组 2026-12-08 11:44–11:47 +08 按本节登记程序复核：5 个文件
当前哈希与 mtime 与 HASH-REGISTRY.md 记载的“当前哈希”逐字一致，
文件自 E 组核查后未再变动；内容证据逐项复核通过（见下表）。据此把
登记更新到当前状态，旧哈希保留在原位置注释与本节表中，不删除。

| 文件 | 登记旧哈希 | R8-A 新哈希 | 改动内容（出处） |
|---|---|---|---|
| `blind/sealed/synth-answers.json`（MANIFEST） | `cb0b338c…6632` | `2a73ce00…6f6d3` | R5 §8.5：s12 key 补 "down a major seventh"、"11 semitones" |
| `bin/grade_blind.py` | `aa67620f…44114d` | `dc463e85…2becdb2` | R6 10:38 补记：chord 分支只取首句计分 |
| `blind/practice/check_score.py` | `04496321…af75afe` | `8d08b8ac…13fea8` | R5 §8.6：part_key 补 "violoncello" 别名 |
| `blind/practice/task1.md` | `799eca22…beac294` | `55a06116…69705` | R5 §4c：进行曲文字补“（小军鼓）” |
| `blind/practice/tasks.json` | `09f70598…330a8` | `7655149b…3be69` | R5 §4c：march required 加 snare |

更新后 `python3 bin/check_isolation.py` 全过（failures []，pass true，
"ISOLATION CLEAN"，exit 0）；grade_blind 夹具 perfect 100.0 / wrong 0.0
不变；check_score task1 进行曲仍全过。更新经 A 组 shared_edit 流程
（独立副本 → 语法检查 → 原子替换 → 测试 → 失败回滚，备份见
r8-work/group-a/backups/）。

诚实边界（无法还原）：改动前的逐字节副本不存在——R5 记录提到的
`/tmp/r4-baseline-hashes.txt` 快照原件已不存在（/tmp 重启即清），本
工作区不是 git 仓库，无版本历史可追溯。本次更新只把登记同步到当前
已核验的状态，不构成对改动前逐字节内容的恢复证明；内容级核查（上表
改动确实存在且与 R5/R6 记载逐字一致）是本次更新的全部依据。
