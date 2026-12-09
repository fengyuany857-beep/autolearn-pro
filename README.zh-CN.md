# AutoLearn Pro — 便携版 1.1.1

AutoLearn Pro 学习执行器的自包含发行版（“候选版”，2026-12-10）。它是一个**学习执行器**，不是老师：你给它一份学习合同（学什么、用什么材料、在什么预算内），它从种子材料中提取主张，用机械练习加以检验，把验证过的内容记入领域知识包，还能把知识包导出到另一台主机。它不替你思考，也不给自己打分：能力只能由密封的独立测试衡量，绝不以执行器自己的分数为准。

**发行状态：CANDIDATE（候选）。**知识要发布为 PUBLISHED，需要独立考官或人工批准；本版没有接通其中任何一方。使用前请先读 `LIMITATIONS.md`。

## 1.1.1 改了什么

- **合并了安全加固（PR #1）。**对 1.1.0-r10 冻结版做源码审计，针对 P0-02 知识包路径边界残留问题做了八轮修复（b1–b8）。独立 Codex 复验确认 V7-01、V7-02 已在范围内修好（截至 b8 的结论为 PARTIAL）。
- **修好了首次启动门禁。**合并后的版本门禁只过了 7/11，于是发版被叫停：S04 是真实回归（缺必需依赖时的硬拒绝丢了，已恢复——run-loop/step 退出码 2 并点名 `requests`，与 r10 一致），S05 是测试过时（审计删掉了依赖覆盖口子后，按加固后的纯手动行为重写了测试）。S07/S09 只是缺引子文件，而发行包按设计就不带这些引子。
- **冻结树上的验证：**门禁 11/11，十套安全回归 205/205，旧套件 14/0，示例包验证与导入通过（66/0）。Codex 对门禁修复的独立复验报了 FAIL（门禁 10/11、旧套件 10/4）；两处失败都已定位到复验沙箱本身（无出口网络；中文 locale 下旧套件喂了英文 `no`，而首次启动按设计应拒绝），Muse 在有网环境与正确 locale 下对同一提交重验通过。Codex 的 FAIL 已记在 `CHANGELOG.md` 和 GitHub Release 说明里，没有藏起来。
- **不宣称修好的：**P0-02。V8-01 未修（见 `CHANGELOG.md`）。仍未解决：GP-002 正式审计、LICENSE / 第三方权利、盲测封存、远端安装验收。
- 示例知识包从 `*-1.1.0-r10.kpack.zip` 改名为 `*-1.1.1.kpack.zip`（文件内容不变；包内清单仍保留 r10 的导出记录）。

## 包里有什么

| 文件 / 目录 | 内容 |
|---|---|
| `README.md` | 本 README 的英文版。 |
| `SKILL.md` | 驱动 Skill（权威来源：Muse 侧的 `autolearn-pro` Skill，原样附带）+ 通用主机操作手册附录：这是什么、能做什么、怎么调用、输入输出、限制。包含强制首次启动门禁一节（1.1.0-r10 引入）。 |
| `CORE.md` | AutoLearn 核心：模块地图，哪些是通用部分、哪些是领域插件。 |
| `RUNTIME.md` | 运行时：`bin/autolearn.py` 的命令行参考与一次运行如何工作。 |
| `ADAPTERS.md` | 模型 / 主机 / 领域适配器接口：确切的约定与如何新增适配器，附最小示例。 |
| `KPACK.md` | 便携知识包（`autolearn-kpack` v1）：格式、验证，以及 `packages/` 里的两个真实示例包。 |
| `INSTALL.md` | 安装依赖与主机探测（`probe`），包括全新安装所缺的 `yt-dlp` 虚拟环境。 |
| `USER-MANUAL.md` | 用户手册：安装、跑一次真实学习、暂停/恢复、导出知识包。 |
| `COMPATIBILITY.md` | 兼容性矩阵：实际测过的主机 / 模型 / 领域组合，以及哪些**没有**验证过。 |
| `dependencies.json` | 机器可读的依赖清单（RC1-F）：24 条，每条都有安装方式、替代方案、权限与功能验证探针。 |
| `bin/bootstrap.py`、`bin/doctor.py` | Bootstrap（工作区布局 + 纯手动安装计划；什么都不安装——`--allow-install`/`--yes` 会被识别但提前失败；请用 `first-run`）与 Doctor（功能性依赖探针，不是存在性检查）。 |
| `CHANGELOG.md` | 版本与变更记录，v1.0 → 1.1.1，按轮次记录。 |
| `LIMITATIONS.md` | 诚实的限制：无独立考官、无听觉评估、无 ASR/OCR、费用 UNKNOWN、无持续调度、外部搜索不稳定。 |
| `bin/`、`core/`、`adapters/` | 执行器代码本身（快照，哈希见下）。 |
| `tests/` | 回归测试套件（最近一次实测结果见 `CHANGELOG.md`；本版未重跑）。 |
| `blind/` | 盲测题库评分夹具（`grade_blind.py` 需要 `questions.json`、`answers.json`、`standard_tables.json`）。密封的能力测试材料（`holdout/`、`blind/sealed/`）有意不随包发布。 |
| `packages/` | 两个真实导出的知识包（见 `KPACK.md`），以及 12 个 R4/R5 测试夹具文本文件（`poison-*.txt`、`r5-claims-*.txt`），`bin/check_isolation.py` 用它们验证 R4 存档。 |
| `examples/minimal-run/` | 一个从零开始的学习示例，附真实执行轨迹（`run.sh` + `EXECUTION-TRACE.log`）。 |

## 快速开始（10 分钟）

```bash
# 从仓库的原始克隆开始——不用先把目录树搬进 HOME；
# run.sh 会在 $TMPDIR 下自己建一个全新的工作区。
# 1. 自检（离线）
python3 bin/autolearn.py probe --no-live
# 2. 交互式跑最小示例（它会拒绝非 TTY 的标准输入；
#    每次首次启动的提示都请自己回答——它什么都不安装）
bash examples/minimal-run/run.sh
# 3. 读最后打印的轨迹（它所在的那个全新工作根目录下的
#    新轨迹，例如 $TMPDIR/autolearn-minimal-*/EXECUTION-TRACE.log——
#    随包附带的 EXECUTION-TRACE.log 是历史产物，不是这次跑的）
```

完整说明见 `USER-MANUAL.md`，安装细节见 `INSTALL.md`。

## 快照身份

- 执行器版本：**1.1.1**（`bin/immunity.py:54`）。
- `bin/autolearn.py` 的 sha256：
  `5d1a5a2581fe2bf605aac15caab3f53c04267dc6567c6ff35842802082fe7444`
- 最小示例包的 sha256（`packages/minimal-demo-1.1.1.kpack.zip`）：
  `791f2581be87ca6d4d7fe86523b3f9b5613f1e7539868e96411cd4c735208a43`
- jrpg-orchestration 包的 sha256（`packages/jrpg-orchestration-1.1.1.kpack.zip`）：
  `74ca663ae814a4597121c4bbbde2d985d63fbd4740e78d39b069c7c0a109b11a`
- 包哈希清单：`HASHES.sha256` 覆盖**冻结的 1.1.1 树**的全部文件——162 项，冻结时已全部验证通过（`sha256sum -c` 全过）。它是本版的清单，不是更早快照的基线。标签 `v1.1.1` 指向冻结提交；`main` 上此后的提交在清单重新生成之前不在清单内。

## 本轮改动的一条规则

执行器把所有状态锚定在一个工作区根目录，该目录**过去是**硬编码的 `$HOME/workspace/autolearn`（R7 手册对应版本里的 `core/ioutil.py:14`）。本轮（R8，A 组）把它改成了可配置——2026-12-08 由该组实测验证：

- `--workspace <目录>`（`bin/autolearn.py` 的命令行参数），或
- `AUTOLEARN_BASE=<目录>`（环境变量；`AUTOLEARN_WORKSPACE` 也接受为别名），或
- 两者都不给时用历史默认 `$HOME/workspace/autolearn`（与旧行为字节一致）。

优先级：显式参数 > 环境变量 > 默认值。两条新路线都实测过：`probe --workspace <新目录>` 会把 `workspace_writable` 报成那个目录；`--workspace` 下的 `ingest` 会把种子落在那里，而不是真实目录树里（轨迹见 `examples/minimal-run/EXECUTION-TRACE.log` §12）。`$HOME` 的替换仍可用，最小示例的主要部分用的就是它。

还有一个缺口（R8-A 的缺口，由该组发现，本轮未修）：
`bin/intent.py generate --out <相对路径>` 是相对于**当前工作目录**写出，而不是相对于工作区——所以设了 `AUTOLEARN_BASE` 但在别的目录下运行时，生成的合同会落到工作区外面。请传绝对路径的 `--out`，或在工作区目录内运行。第二个缺口（本分支已修）：适配器模块过去只从工作区加载；现在先解析工作区的 `adapters/` 覆盖，再解析随包附带的 `adapters/` 树（见 `ADAPTERS.md`）。
