# AutoLearn Pro RC1 安全审计

**审计结论：PARTIAL。** 加固变更供复核，不建议重新生成发布包。发行决定仍受网络边界、跨文件一致性、证据绑定、敏感资料与版权、测试隔离及独立验收阻塞。

## 范围与证据等级

独立读取的是 `main` 基线 `6e4d23ea8440fdb3fdfe740d2ff4e337909d50f5` 的实际源码和跟踪文件，不把历史研发报告或测试绿色当作安全证明。本分支是加固候选，不是重新冻结的发布包，也不构成 Muse 的独立验收。行号以基线为准。`CONFIRMED` 可由源码直接证实；这不代表动态复现。`HYPOTHESIS` 表示存在候选路径但未证实实际结果；`REJECTED` 表示限定表述被证据反驳；`UNKNOWN` 表示证据不足。

基线时从检出根目录运行 `sha256sum -c HASHES.sha256`，147 条均为 `OK`；清单的 SHA-256 是 `bc57b245eb4972545541aa1583fcdca213e92f6fdb2ec4a956cb04dd0e6adbe2`。这只证明该检出文件与基线清单一致，不鉴别发布者，也没有读取或修改外部冻结包。最终结论、实现证据和测试缺口见本次交付的变更、复核及结果记录。

## P0-02 续查：写入边界（未关闭）

续查基线为 `df4845cefe0fcd95737c7867ddce108b348d1d20`。独立验证已确认本地 `commit` 的知识文件叶链接仍可重定向追加；其结论 BLOCKED 不因本次修复侧测试而改变。下表记载按源码查到的应用、安装、工具和开发入口；同一行归并共用目标构造和防护的调用。表中的“原防护”指续查基线，不是 `main` 的原始审计基线。

| 入口、写入点 | 路径来源与信任边界 | 原防护 → 此次处置 | 对应验证或缺口 |
|---|---|---|---|
| `commit_knowledge`：域目录、`.lock`、`knowledge.jsonl`、`manifest.json` | 经标识符检查的 CLI 域名或适配器域名；域中已有文件不可信 | 原只检查域目录；锁直接截断，知识直接追加。现在预检全部叶节点，锁不截断，追加在已验证描述符上执行，manifest 同目录原子替换 | `test_safe_writes.py`：知识叶链接、锁、合法提交；未模拟跨文件崩溃 |
| `cmd_promote`（含冲突隔离）、`cmd_quarantine`、`cmd_regress`、`cmd_revoke`、`cmd_publish` | 域 ID、撤销项 ID、时间戳生成的知识、manifest、回归/撤销报告 | 原有域边界与不同程度的叶预检；直接覆盖知识。现在走原子替换，复合修改预检主要目标；没有统一域事务锁 | 回归中的异常目标和文件层测试；每命令的合法写入、异常及并发矩阵未完成 |
| `_record_counterexample`、`_link_passed_test_to_base` | 本地实践结果派生的域及知识 ID；域中的持久化证据 | 原已有域锁，但直接覆盖或写固定 `knowledge.jsonl.tmp` 再替换。现在使用不截断的锁及专属暂存文件 | 文件层独占暂存及异常回归；未逐入口动态验证 |
| `core/kpack.py:import_pack` | 外部 ZIP 的记录及经验证的目标域标识符；只写目标域知识、manifest 与导入证据，不写全局种子或 runs | 原有严格包校验、路径预检及逐文件原子替换；现增加目标类型与链接数预检、描述符相对替换；没有取得域事务锁 | 既有安全套件覆盖合法包、拒绝、修订冲突和证据归档；未覆盖跨文件崩溃/并发 |
| `cmd_create_run`、`cmd_step`、`cmd_run_loop`、`cmd_finalize`、`cmd_enqueue`、`cmd_cancel`、`cmd_expand`、决策历史/请求/提议 | 合法 run/contract ID、检查点、模型记录及内部名称；`runs/`、`contracts/` 内合同、ledger、checkpoint、lease、锁、日志、取消标记、backlog、决策文件、冻结副本与恢复目标 | 原有路径预检与部分锁，但也有直接覆盖、删除、追加。CLI Python 路径接入统一层；决策历史加入专用锁；未改变 lease/run 执行事务协议 | 文件层覆盖锁、追加、替换、删除拒绝及异常；未逐入口验证 lease、备份恢复和临界区 |
| `cmd_eval`、`cmd_compare`、`cmd_audit`、`cmd_retest_pack` | CLI 的域/run/set 标识符及内部时间戳；运行、域或工作区根内生成报告 | 原为基于字符串路径的原子写；现经工作区归属和描述符相对替换 | 文件层覆盖；未逐报告验证 |
| `cmd_ingest`、随仓 `generic_research`/`jrpg_orchestration` | seed ID、来源及工具输出；`seeds/` 内的 `seed.json`、`extracted.txt`、`cues.json` | 原预检目标名后 mkdir/写入；Python-owned 输出改用统一层，向种子目录投放的外部进程输出另列 | 文件层覆盖；未逐适配器验证 |
| `cmd_ingest`、`_video_multimodal` 的第三方工具输出 | `pdftotext`、`yt-dlp`、`ffmpeg` 接收输出路径：`paper.txt`、字幕、视频、帧、音频；其中部分名称由工具生成 | Python 预检不约束第三方打开路径；未迁移至受控暂存/导入；仅 Python 下载文件删除改走描述符 | 仍需加固；未验证 |
| `core/ioutil.py` 目录创建、追加、锁、暂存、替换、清理 | 受管调用传入工作区边界；未指定 `base` 的调用必须保证路径来源可信 | 逐组件打开、不跟随链接；对实际打开的文件做类型及链接数检查；暂存名独占，同目录替换；不再沿路径重开来验证写入 | 文件层的路径、链接、暂存冲突、替换失败、并发追加、能力缺失回归 |
| `core/firstrun.py`、`core/hostcap.py`、`bin/doctor.py` 探测及回执 | 选定工作区、独占探测目录及固定名称，Doctor 另有系统临时目录与显式 `--out` | 原 first-run/探测已有路径检查和临时目录；回执与部分探测文件写入接入统一层。探测目录创建/清理、Doctor 直接输出仍未统一。first-run 声明手工依赖管理，应用不自动安装 | 既有 first-run 测试；未验证真实依赖安装或探测目录并发变更 |
| `bin/bootstrap.py` 安装布局与代码复制 | 操作者授权的 `--source`/工作区；创建布局、复制源码/资源和问答模块 | 现有覆盖策略与授权流程保留；mkdir、copy2 未迁移。停用自动安装不等同于保护布局写入 | 未验证；需要单独安装/布局测试 |
| `core/kpack.py:export_pack`、`core/transfer.py:freeze_corpus_snapshot`、`bin/intent.py` | 操作者指定的输出，及快照调用者提供的 corpus roots；ZIP、快照目录、manifest、合同 | 显式外部输出不是工作区内隐式写入授权；快照检查目标为空及不位于源下，但尚未约束每个生成目录项。未迁移 | 未验证；不能将显式目的地视为跟随链接的同意，也不能将快照源路径用于目的地而不验证 |
| `bin/grade_*`、`blind/practice/check_score.py`、`bin/doctor.py --out` | 操作者显式报告路径 | 直接输出保留，未接入统一层；stdout 由调用方管理 | 未测试链接拒绝 |
| `examples/minimal-run/run.sh`、`bin/check_isolation.py`、`bin/build_r5_split.py`、`blind/practice/build_practice_files.py` | 脚本指定的临时根、输出根、开发夹具及评估目录；示例还重定向 trace/pack | 现有独占临时根或开发路径假设保留；shell 重定向、copy、开发资产写入及 scratch 清理未迁移 | 不是统一层覆盖；未逐项复验 |
| 解释器、子进程、可信本地适配器、手工依赖管理 | 继承的宿主权限、解释器缓存、工作目录、用户选择的代码/命令 | 非应用受管文件层；不声称能约束这些组件，也未运行实际依赖安装 | 需分别制定宿主执行和文件权限策略 |

**威胁模型。** 目标是拒绝受管数据名字越界、预植链接/特殊文件，以及路径预检后被链接替换时的误写。写入层从 `/` 逐级获取目录描述符，以 `O_DIRECTORY | O_NOFOLLOW` 打开目录，使用相对描述符操作和 `O_NOFOLLOW` 打开追加及锁文件，并检查该描述符指向的是单链接普通文件。显式选定的工作区根仍按旧语义先规范化；不是任意路径链均可规范化后写入。缺少所需 POSIX 原语时，迁移过的操作拒绝；不将此行为外推至未迁移入口。

**不保证的性质。** 描述符缩小了路径检查和使用间的竞争窗口，但不是目录/挂载沙箱。对目标名称的检查与 rename/unlink 并非不可分割；不承诺抵御有能力在操作期间移动目录、给打开的 inode 增加硬链接、替换锁文件或更改进程/代码的主体。锁仅协调使用同一锁 inode 的协作进程，不能代替工作区权限控制。单文件替换不意味着跨文件提交；进程被强制终止仍可能遗留暂存文件或截断追加记录，目录同步失败也可能发生于替换之后。发布仍阻塞。

## 七项基线判定

| ID | 结论 | 基线证据与影响 |
|---|---|---|
| P0-01 | CONFIRMED | `adapters/programming.py:24–50,55–95` 把任务或存储的测试内容交给 Python 进程；临时目录和超时不改变子进程的账号、继承环境或系统权限。`bin/autolearn.py:1110–1112,1860,2004–2013,2192,2903–2907` 分别连接适配器执行、回归、晋升、评估和复测。各间接路径有各自的状态、适配器、证据或测试前提；导入自身不等同于代码立即执行。 |
| P0-02 | CONFIRMED | `core/kpack.py:623–629,687–711` 把调用方域名和包内种子 ID 用于本地路径，并且在完全验证本地目标前建目录；`core/ioutil.py:91–101` 的确定性临时文件名进一步扩大链接风险。ZIP 未调用通用解压，但这不保护由 JSON 字段构造的路径。 |
| P1-01 | CONFIRMED | `core/kpack.py:491–585` 把 ZIP 名称转成集合，只为自报的文件条目核哈希，且在记录数量不匹配后返回 `ok: true`。`import_pack` 随后再开文件（605–622），不能保证写入的是同一份已验证快照。 |
| P1-02 | CONFIRMED | `core/kpack.py:643–671` 仅当特定引用缺失才降级；缺少这些引用的 `VALIDATED` 行可不进入降级分支。全量包的种子和通过记录也是包发布者自报，不是本地重新验证。 |
| P1-03 | CONFIRMED | `examples/minimal-run/run.sh:82–101,138–139,211–212,252–253` 无条件代答，并在失败时重试赞成。`bin/bootstrap.py:253–286` 是另一条安装路径，使用两个预置参数而非共享问答流程。 |
| P1-04 | CONFIRMED | `core/firstrun.py:744–753` 已初始化时提前返回，甚至改写执行器版本；`983–1022` 仅对“否”做运行时依赖检测、又提示重复 first-run。“是”不代表依赖仍在；文件也没有绑定依赖计划。 |
| P1-05 | CONFIRMED | `examples/minimal-run/run.sh:40–55,57–69,114–123,245–249` 从普通布局多向上取一级；删除目标仅做字符串比较，绝对化、链接及重叠不受统一约束。实际危险路径未运行。 |

## 异构审计视角

### A. 安全与授权

- **A-01（P1，CONFIRMED）** `core/domain.py:90–119` 将工作区目录放入进程级模块搜索路径，并按域及包衍生的 manifest 提示执行通用模块导入。可信插件和数据型域名没有清楚隔离。触发前提是随后有命令进入适配器加载；并非每个包都能提供一个可执行插件。
- **A-02（P1，CONFIRMED）** `core/firstrun.py:121–144,275–303,866–898` 把测试环境变量和自由文本依赖清单接入生产安装计划。仍需用户输入“是”，但计划不是代码侧固定安装目标；“只在测试用”字样不构成限制。
- **A-03（P1，CONFIRMED）** `core/research_tools.py:229–258` 的域检查是内容来源过滤，不是网络边界；请求默认跟随重定向，响应正文在截断前已完整读入。`bin/autolearn.py:485–490` 的直接 Web 摄取同样没有出站地址和字节边界。适配器的 `PUBLIC_ONLY` 条件授权搜索，不证明最终目的地公开。未发起任何边界探测；具体可访问范围取决于部署网络。发布前应做出站控制和流式限额，或明确禁用自动网络摄取。
- **A-04（P1，HYPOTHESIS）** 外部资料或模型提议可能影响驱动器的后续工具调用。`bin/autolearn.py:1446–1554` 验证提议格式和决策，但无法单独证明外部宿主如何区分资料与指令。没有运行注入示例；需要 Muse 在实际宿主用无害资料独立验证授权隔离。
- **A-05（P1，CONFIRMED）** `bin/doctor.py:378–383` 即使 `--no-live` 也调用 `core/hostcap.py:165–175,202–208` 的网络探测；first-run 在问答前调用该 Doctor 路径。基线搜索使用固定公开查询，不是已证实的私人资料外传，但“不联机”选项没有覆盖全部探测。
- **A-06（P1，CONFIRMED）** `bin/doctor.py:298–333`、`core/hostcap.py:85–119` 在固定工作区名称下运行持久化探测并递归清理，未确认目录属于探测本身。first-run 可在询问前触发；合法同名数据也可能受影响。未运行基线清理路径。

### B. 数据完整性与运行正确性

- **B-01（P1，CONFIRMED）** `bin/autolearn.py:746–789,802–805` 的本地 `commit` 接纳调用方提供的单位，使用 `setdefault` 而非重新判定信任区；`1973–1975` 又把现有 `VALIDATED` 状态视为无需晋升。触发前提是能调用已解锁 CLI（或其 Python 函数）并提交外部单位；这不是对不同 OS 用户的越权证明。
- **B-02（P1，CONFIRMED）** `core/kpack.py:675–684` 仅在目标已存在对应 ID 时应用撤销。若先接收只列撤销、不包含该行的包，随后接收旧行，没有可查的撤销墓碑。撤销本身也不能从自带哈希推出授权。
- **B-03（P1，CONFIRMED）** `core/kpack.py:621–625,687–759` 在多个独立文件之间执行非事务更新，读 revision 后没有与其他知识写入者共享的事务；`bin/autolearn.py:2030–2059` 晋升也分开写。一次原子替换不能保证整个导入、防止并发丢失更新或实现崩溃回滚。
- **B-04（P1，CONFIRMED）** `bin/autolearn.py:703–722,1986–2005` 将不同运行的通过记录以知识 ID 合到一个索引；`bin/immunity.py:756–805` 的晋升有基于测试 ID 的条件。当前匹配不能单靠 ID 证明测试绑定了同一域、同一知识记录和内容。需核定所有调用者并收紧本地证据绑定。
- **B-05（P1，HYPOTHESIS）** `bin/autolearn.py:998–1007` 的费用类别来自队列项，其中一个分支使用真正本地的零费用适配器。该设计不能用于保护未来付费适配器，但本次没有证实当前分发代码会因此发出计费调用。
- **B-06（P1，CONFIRMED）** `bin/autolearn.py:2193–2200` 的泄漏排除把完整队列项 JSON 与测试任务字段 JSON 做精确相等比较；封装在队列项对象中的相同任务文字不会因此被识别。评分报告已有“非独立”限定；不能用排除计数证明未泄漏。

### C. 发行与实际用户体验

- **C-01（P1，CONFIRMED）** Git 跟踪 `blind/questions.json`、`blind/answers.json`、样例答案、练习正确解及对抗夹具。`blind/sealed/` 与 `holdout/` 无跟踪文件。历史可见题库是评分器/回归夹具，不是独立盲测；缺少封存材料也不构成安全证明。
- **C-02（P1，CONFIRMED）** 基线未跟踪 `LICENSE`、`COPYING` 或 `NOTICE` 匹配文件。公开发行前须由权利人明确项目许可证、第三方材料来源及再分发许可。源码审阅不能替权利人授予许可。
- **C-03（P1，CONFIRMED）** `examples/minimal-run/EXECUTION-TRACE.log` 和若干历史测试仍有开发机绝对路径或假定外部开发材料；这不是已发现有效密钥，也不是敏感信息检查通过。样例 ZIP 只核对了结构和有限元数据；公开前须人工清查包内文本、来源、版权和历史材料。

## 明确否定与保留

- **REJECTED：** “包内 SHA-256 自校验足以证明来源真实或知识正确”。完整性、发布者真实性、证据有效性和结论正确性是四种不同的属性。
- **REJECTED：** “本分支工作区校验拒绝就能隔离同 UID 的恶意进程”。应用门禁不是权限系统；现有工作区写权限、可信代码位置及宿主执行环境必须由部署者管控。
- **UNKNOWN：** 外部冻结包的实际字节、仓库历史及二进制资料中的所有敏感材料、所有第三方版权授权、跨平台依赖行为，以及 Muse 独立验收的结果。未交付 `INDEPENDENT-VERIFICATION.md`。

## 公开发行阻塞项

1. 对外请求需要明确的出站、重定向、响应体大小控制，以及宿主工具授权与提示注入的独立验证（A-03、A-04）。
2. 对知识和证据事务做并发、崩溃及恢复加固；本地通过记录必须绑定到对应域、单位和被测试内容。费用类别及运行状态约束仍需要隔离验证（B-03、B-04、B-05）。
3. 核查旧工作区中已导入的高信任知识，制定来源真实、授权明确的撤销政策；不要将可见题库或泄漏比较计数作为盲测证据（B-06、C-01）。
4. 由项目权利人确认 LICENSE、第三方材料再分发权限；清查跟踪内容、归档包及 Git 历史中的敏感资料、私有路径和历史测试污染（C-02、C-03）。本分支未擅自删除有效资产。
5. 完成隔离的既有套件、不同宿主环境/真实用户路径和 Muse 独立验收；外部原冻结包未访问。即使后续验收通过，合并、再冻结和公开发布仍须用户授权。

## P0-02 b2 续查：事务与残余写入边界（未关闭）

续查基线为 `2f43c8f`（在其祖先 `df4845c` 之上）。P0-02 仍未关闭：修复侧验证不构成 Muse 的独立验收；本轮后的状态为 PARTIAL，待独立复验与远程安装验收。修复前行为的唯一引用为独立验证目录中的 `INDEPENDENT-VERIFICATION.md` 与 `verify-clean/evidence/local-leaf-final.log`；本轮未在旧提交上重放越界写入。

### b2 写入点清单

下表按 b2 轮静态 `rg` 清单（bin/core/adapters/blind/examples 中的 `write_text|write_bytes|open(..w/a)|ZipFile(..w)|copy2|mkdir|makedirs|ET.write|json.dump|shell 重定向`）逐项记录入口、目标来源、信任边界、修复前防护、修复方式与对应测试。共享同一写入层的入口归并在同一行。

| 入口 | 目标路径来源 | 信任边界 | 修复前防护 | 修复方式 | 对应测试 |
|---|---|---|---|---|---|
| `bin/autolearn.py:cmd_ingest`（local/audio）、随仓适配器 `generic_research.py`、`jrpg_orchestration.py` | 经 `identifier` 检查的种子 ID 与固定叶名；`seeds/` 内 `extracted.txt`、`seed.json`、`cues.json` | 种子 ID 来自 CLI/适配器，叶名固定；域目录不可信 | 目标名预检 | `atomic_write_text`（base=BASE） | `IngestTests.test_local_ingest`、`test_audio_ingest_fake_tools` |
| `cmd_ingest`、`_video_multimodal` 第三方工具输出 | `pdftotext`、`yt-dlp`、`ffmpeg` 的输出路径参数；产物名 `paper.txt`、`sub-*.vtt`、`frame-*.jpg`、`audio-sample.wav` | 外部进程继承宿主权限，其写入路径 Python 预检管不到 | 无（工具直接写目标目录） | `safe_stage_dir` 独占暂存目录承载全部工具输出；`import_staged_file` 仅导入 `O_NOFOLLOW` 单链接普通文件的预期产物，其余随暂存目录清理 | `IngestTests.test_paper_ingest_fake_pdftotext`、`test_paper_ingest_symlinked_product_refused`、`test_video_ingest_fake_tools`、`test_video_ingest_symlinked_subtitle_refused`、`StageDirTests` |
| `commit_knowledge`、`_record_counterexample`、`_link_passed_test_to_base`、`cmd_quarantine`、`cmd_revoke`、`cmd_regress`、`cmd_publish`、`cmd_promote`（含冲突隔离）、`cmd_finalize` | 域 ID/知识 ID；`domains/` 内 `knowledge.jsonl`、`manifest.json`、报告与 `.lock` | 域目录内文件不可信 | 域边界 + 各命令不等的叶预检；直接覆盖 | 全部进入 `domain_txn`（`.lock` flock + 进程内重入深度）；读在锁内重读；预检/版本检查仍在锁前，拒绝不产生文件 | `DomainCmdTests`（合法写入及链接/毒化 journal 拒绝）、`TxnTests.test_reentrant_txn_no_deadlock` |
| `core/kpack.py:import_pack` | 经验证的目标域标识符；`knowledge.jsonl`、`manifest.json`、`imported_pack_evidence.json` | 包内容不可信，目标域标识符经校验 | 严格包校验 + 逐文件原子替换，无锁 | `domain_txn` 内 `atomic_write_many`（`.txn.json` 日志，崩溃后下一域操作前滚）；修订在锁内复查 | `ImportRejectionTests`（链接叶、链接域、修订冲突、坏包的哨兵/清单不变）、`ConcurrentDomainTests`、`TxnTests.test_roll_forward_after_each_crash_point`、`test_corrupt_journal_fails_closed`、既有 `test_security_kpack.py` 66 项 |
| `bin/bootstrap.py:layout_workspace` | 操作者授权的 `--source` 与工作区 | 源码树半可信，目标父目录不可信 | 已存在即跳过的 copy2/mkdir | `safe_mkdir` + `safe_copy_file`（base=解析后的工作区根）；父目录链接拒绝，既有叶（含符号链接）仍跳过 | `WriterMigrationTests.test_bootstrap_layout` |
| `core/kpack.py:export_pack` | 操作者显式 `--out` | 目标目录为操作者选择 | 直接 `ZipFile(out,'w')` | ZIP 先入 `BytesIO`，再 `write_explicit_bytes`（父目录链接按 `resolve_base` 同策略放行，叶链接/硬链接拒绝） | `WriterMigrationTests.test_export_pack_legit_and_linked_out`、`test_explicit_write_legit_and_leaf_refusals` |
| `core/transfer.py:freeze_corpus_snapshot` | 调用方 corpus roots 与快照名 | 快照源文件与目标都不可信 | 目标为空且不位于源下的检查 | `safe_mkdir`/`atomic_write_*`（base=dest）；源文件以不跟随链接的单链接普通文件读取，链接/硬链接语料文件 `ValueError` 指名拒绝；`rel`/目标越界拒绝 | `WriterMigrationTests.test_freeze_legit_and_refusals` |
| `bin/intent.py`、`bin/doctor.py --out`、`bin/grade_blind_split.py`、`bin/grade_synth.py`、`bin/grade_poison.py`、`blind/practice/check_score.py` json_out | 操作者显式输出路径 | 叶节点不可信 | 直接 `write_text` | `write_explicit_text`：父目录规范化放行（操作者策略同 `resolve_base`），叶链接/硬链接/非普通文件拒绝，原子替换 | `test_explicit_write_legit_and_leaf_refusals`、`test_doctor_out_refused_and_legit`（顺带修复 `doctor.py:main` 中 `write_explicit_text` 的 NameError） |
| `bin/doctor.py` 工作区持久化探测 | `BASE` 下独占 `TemporaryDirectory` 内固定名 | 探测目录独占 | `write_text` | `atomic_write_text`（base=探测目录） | `test_doctor_out_refused_and_legit`；目录本身分类为独占临时目录 |
| `blind/practice/build_task5.py:140`、`blind/practice/build_practice_files.py`、`bin/build_r5_split.py` | 仓库内固定开发资产路径（`HERE`/仓库根） | 开发资产边界，非工作区数据 | `ET.ElementTree(...).write` / `write_text` 直接写 | 提取 `_write_xml` 助手：先序列化到 `BytesIO` 再 `atomic_write_bytes`（base=HERE/ROOT）；与旧 `ET.write` 输出逐字节一致 | `WriterMigrationTests.test_xml_writer_byte_identical` |
| `bin/check_isolation.py` | `mkdtemp` 独占临时根内复制 | 源文件经 O_NOFOLLOW 普通文件读取 | `shutil.copy2` | `safe_copy_file`（base=临时根）；`mkdtemp`/`rmtree` 保留（rmtree 不跟随链接） | `test_check_isolation_copy_uses_safe_copy` |
| `examples/minimal-run/run.sh` Python heredoc | 脚本独占 mktemp 根与操作者指定输出 | 脚本内 heredoc 构造的合同/ZIP | `open(p,'w')`、`ZipFile(dst,'w')` | heredoc 接入 `core.ioutil` 的 `write_explicit_text/bytes`；`$TRACE` 内 shell 重定向为独占临时根残留分类，未迁移 | `bash -n` 语法检查；分类记录见回归报告 |
| `core/firstrun.py`、`core/hostcap.py`、`bin/doctor.py` 其余探测写入 | `TemporaryDirectory`/探测目录 | 独占临时目录 | 已有路径检查 | `firstrun` 探测基目录改 `safe_mkdir`，其余 `atomic_write` 已接入 | 既有 first-run/hostcap 回归 |

### 域事务设计（b2）

- `domain_txn(domain_dir, base)`：对 `<domain>/.lock` 取 flock；进入时执行 `recover_txn` 前滚残存 `.txn.json`；进程内以解析后路径为键的重入计数避免同进程嵌套 flock 自锁（flock 对同进程第二 fd 会阻塞）。
- `atomic_write_many(dir, entries, base)`：必须在 `domain_txn` 内调用；先对全部叶名 `check_write_target` 预检（叶名严格正则，无分隔符），原子写日志 `.txn.json`（`{"version":1,"entries":[{name,sha256,text}]}`），逐条原子替换应用，最后 `safe_unlink` 日志。日志自身原子替换，故日志要么缺席要么完整。
- `recover_txn`：日志存在时严格解析，校验每条叶名为纯叶且 sha256==sha256(text)，幂等前滚后删除；损坏或不可验证的日志（含链接/非普通叶、坏哈希、非 version 1）→ `WorkspacePathError`，文件不变、日志留待人工复核。
- 包裹的域读改写：`import_pack`（3 文件日志化）、`commit_knowledge`、`_record_counterexample`、`_link_passed_test_to_base`、`cmd_promote`（含冲突隔离）、`cmd_quarantine`、`cmd_revoke`、`cmd_regress`、`cmd_publish`、`cmd_finalize`。所有锁前预检/校验（含 `expected_revision` 预检）保留在锁前，拒绝路径不产生任何工件；修订与行在锁内重读复查。

### 旧格式导入（b2 验证）

`format_version<1`/缺失的包直接 `PackError` 拒绝且工作区零工件；v1 包内单位一律降为 `CANDIDATE`（VALIDATED 行只是声称），种子/通过记录归档进目标域 `imported_pack_evidence.json`，不写入全局 `seeds/`、`runs/`；成员名绝不按名解出（含 `../evil` 式成员名因成员集不符拒绝；`../x`、`/abs/x` 式种子/知识 ID 拒绝）。在临时目录中用无害自造包验证，未重放任何越界写入；见 `tests/test_legacy_import_b2.py`。

### 残余风险（非穷尽声明）

- **清单边界：** 本轮为 `rg` 静态清单，范围 bin/core/adapters/blind/examples。反射式/动态适配器加载（`core.domain.load_adapter` 对工作区适配器）、插件机制、第三方库内部输出（requests、zipfile 读端、ffmpeg/yt-dlp/pdftotext 除暂存目录外的行为）未被枚举。
- **并发边界：** flock 为协作式，只约束遵守同一锁 inode 的进程；同一 UID 的恶意对等进程、可变形挂载、遍历中途的目录重定位、open/fstat 后追加的硬链接不在覆盖内；描述符遍历不是内核沙箱。
- **跨文件边界：** run 级状态（lease/checkpoint/ledger/events/决策文件）仍是逐文件原子，没有纳入跨文件日志事务。
- **日志信任：** 恢复信任良构日志（叶名受限、sha 校验）；能写 `.txn.json` 的同 UID 攻击者超出范围。
- **显式输出策略：** `write_explicit_*` 按 `resolve_base` 同策略放行操作者选择的父目录链接，仅叶链接/硬链接/非普通文件被拒绝。
- **已分类未迁移：** `run.sh` 的 `$TRACE` 重定向、`check_isolation.py` 的 `mkdtemp`+`rmtree`、Doctor `TemporaryDirectory` 探测按独占临时目录分类保留。
- **外部工具自身：** 工具进程不受沙箱约束；只有输出落在私有暂存目录、产物按单链接普通文件导入。
- **持久性：** 断电耐久以文件+目录 fsync 为限。
- **协议与交付：** b1 验证者的正式审计协议通道（`hatch_gws_cli`）不可用，本报告不声称协议级通过；提交仅存在于本地，无合规的 GitHub 写批准通道——`origin/security-hardening-rc1` 与 PR #1 head 仍为 `df4845c`（`git ls-remote`、`gh pr view` 核实：PR open/draft/unmerged，main `6e4d23e`）；远端干净克隆 + 安装验收未执行。
- **遗留项：** LICENSE/第三方再分发权与封存盲测缺口（C-01、C-02）按 b1 结论保持开放，不在本轮范围。

## P0-02 b3 续查：线程绑定事务与域多文件写入日志化（未关闭）

续查基线为 `305f2a0`（在 b2 `2f43c8f`/`d0ba2c9` 之上）。P0-02 仍未关闭：本轮为修复侧自验，非独立验收。修复前反例证据为 `INDEPENDENT-VERIFICATION-b2.md`（SHA-256 dd844139…5477642）及 `verify-clean-b2/`；本轮另在 `305f2a0` 干净克隆上以真实子进程 `os._exit(73)` 重放逐入口崩溃矩阵（证据见仓库外 `b3-evidence/`）。

**b2 更正注记：** b2 文中 `domain_txn`“进程内重入计数”实际未绑定线程——非持有线程不经 flock 直接进入，b2 的自验用例只覆盖同线程嵌套；b2/import_pack 的“never a torn mix”表述只对进入域锁的读者成立，无锁读者可见逐条 rename 的中间态；b2 清单为静态枚举，`逐入口` 动态崩溃矩阵本轮才补齐（b2 覆盖的是 import_pack/atomic_write_many 原语层）。细节见下表与本节。

### b3 写入点登记表

| 入口 | 目标路径来源 | 信任边界 | 现有防护 | b3 修复方式 | 对应测试 |
|---|---|---|---|---|---|
| `commit_knowledge` | 域 ID；`knowledge.jsonl`、`manifest.json`、`.lock`、`.txn.json` | 域内已有文件不可信 | b2 起 `domain_txn` + 叶预检 | 全部行在锁内读取后查重；知识+manifest 同一 `atomic_write_many` 日志事务；revision = `core.domain.next_revision`（manifest 与全部行 revision 最大值 +1）；重复提交遇旧版撕裂态（行 revision > manifest）时把 manifest 调和到最大行 revision；`.txn.json` 加入预检 | `CrashMatrixTests.test_commit_crash_journal_point`、`test_commit_crash_manifest_point`、`test_commit_duplicate_after_manifest_crash`、`test_legacy_torn_reconcile`、`test_legacy_torn_reconcile_all_rows` |
| `_link_passed_test_to_base` | 域 ID、步骤项知识 ID；`knowledge.jsonl`、`manifest.json` | 同上 | b2 `domain_txn` | 知识+manifest 同一 `atomic_write_many`；revision 经 `next_revision` | `test_link_crash_journal_point`、`test_link_crash_manifest_point` |
| `cmd_promote`（VALIDATED 写入） | 域 ID、知识 ID；`knowledge.jsonl`、`manifest.json` | 锁外评估内容可被并发改写 | b2 `domain_txn` 内仅复查存在/zone/revision | `_promote_evaluate` 同一函数锁外仅作前置筛选，锁内对重读内容重做 imported_from/zone/admission（含 rebuild-tests 重试、evidence_verdicts）/冲突判定；只按锁内判定行动，CAS 用锁内 manifest；知识+manifest 同一 `atomic_write_many`，写入的就是锁内已验证的行对象 | `test_promote_crash_journal_point`、`test_promote_crash_manifest_point`、`StaleAdmissionTests.test_row_replaced_under_lock_refused`、`test_imported_from_inserted_under_lock_refused`、`test_legit_promote_still_works` |
| `cmd_promote`（冲突隔离） | 同上（仅 `knowledge.jsonl`） | 同上 | b2 `domain_txn` | 锁内重判仍为冲突且 zone 非 VALIDATED/QUARANTINED/REVOKED 时置 QUARANTINED，仅知识单文件原子写（单文件不需跨文件事务；manifest revision 不增，与基线一致） | `StaleAdmissionTests`（锁内重判路径）；既有 `DomainCmdTests.test_promote_refusal_paths` |
| `cmd_regress`（有变更 / 无变更） | 域 ID、时间戳叶 `regress-<stamp>.json` | 同上 | b2 `domain_txn` | 有变更：知识+manifest+regress 报告同一 `atomic_write_many`（报告含 `manifest_revision` 后序列化）；无变更：仅报告单文件原子写 | `test_regress_crash_journal_point`、`test_regress_crash_manifest_point`；无变更路径由既有 `DomainCmdTests.test_regress_legit_and_linked` 覆盖 |
| `cmd_revoke`（事务 + 报告改写） | 域 ID、命名空间知识 ID、时间戳叶 `revoke-<kid>-<stamp>.json` | 同上；kid 用于叶名 | b2 `domain_txn`；`_TXN_LEAF` 放宽允许 `:`（首字符仍字母数字、无分隔符） | 知识+manifest+报告（`status: regress_pending`、`regress_summary_after_revoke: {status: pending}`）同一 `atomic_write_many`；regress 子进程仍在锁外运行（同一把锁），完成后单文件改写报告为 `status: complete` | `test_revoke_crash_journal_point`、`test_revoke_crash_manifest_point`、`test_revoke_crash_report_rewrite` |
| `core/kpack.py:import_pack` | 经验证的目标域标识符；三文件日志事务（b2 已建） | 包内容不可信 | b2 `atomic_write_many` | 仅 revision 计算改用 `next_revision`（含既有行与新行） | 既有 `ImportRejectionTests`、`ConcurrentDomainTests`、`test_security_kpack.py` 66 项 |
| `core/kpack.py:export_pack`（读者） | 域 ID；操作者显式 `--out` | 域目录可为撕裂中间态 | b2 起只读、无锁 | `identifier`/`workspace_path` 先校验 domain_id；域目录存在时在 `domain_txn` 内先前滚日志再读知识+manifest（一致快照）；缺失域不创建 | `test_export_pack_rolls_forward`、`test_export_absent_domain_not_created`、`test_export_pack_bad_domain_id_writes_nowhere` |
| `cmd_apply`（读者） | 域 ID；只读知识+manifest | 同上 | b2 起只读、无锁 | 域目录存在时 `domain_txn` 内读取（先前滚） | `test_cmd_apply_rolls_forward` |
| `cmd_finalize` | run ID；`contract/ledger/checkpoint`、events | run 目录内文件不可信 | b2 起 run 锁内写 | `_load_run`+`classify_stop` 移入 run 锁内：判定与写入用同一锁内快照 | 既有 `DomainCmdTests.test_finalize_legit` |
| `_record_counterexample` | 仅 `knowledge.jsonl` | 同上 | b2 `domain_txn` + 单文件原子写 | 不变（单文件写，登记） | —（无新增） |
| `cmd_quarantine` | 仅 `knowledge.jsonl` | 同上 | 同上 | 不变（单文件写，登记） | 既有 `DomainCmdTests.test_quarantine_legit_and_linked` |
| `cmd_publish` | 仅 `manifest.json` | 同上 | 同上 | 不变（单文件写，登记） | 既有 `DomainCmdTests.test_publish_legit` |
| `domain_txn` / `atomic_write_many`（原语） | `<dir>/.lock`、`.txn.json`、条目叶 | 同进程多线程与协作进程 | b2：flock + 进程全局重入计数 | 重入归属绑定 `threading.get_ident()`：仅持有线程可嵌套或调用 `atomic_write_many`；其他线程经 `safe_lock`（独立 open file description 的 flock）阻塞等待；`_TXN_LEAF` 放宽允许 `:` | `ThreadTxnTests`（test_two_threads_serialized、test_eight_threads_200_increments、test_same_thread_nested_txn_and_many、test_many_from_non_holder_thread_refused） |

### b3 有效保证（只声明这些）

1. 协作线程与协作进程在同一域上通过 `domain_txn` 串行；同线程嵌套合法；非持有线程不能调用 `atomic_write_many`。
2. 域多文件写入（commit、link、promote、regress、revoke、import_pack）：崩溃发生在日志落盘前 → 全部旧状态；日志落盘后 → 下一次任意 `domain_txn`（含 `export_pack`/`cmd_apply` 读取）前滚到完整新状态。不保证在该“下一次加锁操作”之前无锁读者看不到撕裂。
3. revision 不重用：`next_revision` 取 manifest 与全部行最大值 +1；重复提交可调和旧版撕裂态。
4. promote 写入只依据锁内对实际内容重做的 admission/imported_from/冲突判定。
5. 只针对 `os._exit` 进程退出注入；未做真实断电/存储故障；耐久性以 fsync 为限。恢复过程中 I/O 失败可能留下部分新文件与日志，需再次恢复；畸形日志 fail-closed 需人工处理（沿用 b2 边界）。

### b3 单文件写登记与偏差

- 单文件写（不需跨文件事务，登记即可）：`_record_counterexample`、`cmd_quarantine`、promote 冲突隔离分支、`cmd_publish`、regress 无变更时报告、`cmd_audit`/`cmd_compare`/`cmd_retest_pack` 报告。这些单知识写不增 manifest revision（与基线相同）。
- 偏差：`cmd_promote` 未把 `.txn.json` 加入预检（既有 `test_promote_refusal_paths` 要求硬链接 `.txn.json` 时拒绝路径仍返回其判定；日志叶在真正进入事务时由 `recover_txn`/`atomic_write_text` 校验）；`_TXN_LEAF` 放宽允许 `:`；commit 由追加改为整文件替换（日志含完整知识文本，IO 约翻倍）。
- 不在本轮范围：同 UID 锁替换、内核级挂载/目录迁移/新增硬链接竞态、promote 依赖的 runs/seeds 跨命名空间读取（B-15）、GP-002 正式审计、远端干净克隆/安装验收（无合规推送通道，未执行）。

### b3 证据（仓库外 `~/workspace/autolearn/security-audit-work/b3-evidence/`）

- 新测试 `tests/test_txn_b3.py` 25 项：修复后 25 OK（`suite-test_txn_b3.log`）；在 `305f2a0` 克隆上 22 失败 / 3 通过（`baseline-test_txn_b3.log`；通过项为同线程嵌套、合法晋升、不存在域不被创建——行为本就未变）。
- `crash-matrix.json`（`crash_matrix.py`/`cm_child.py` 生成）：fixed 11/11 PASS。baseline：manifest 写入点 5 个操作均撕裂（commit 行 [1,2]/manifest 1；link/promote/regress/revoke 知识已变而 manifest 未增，regress/revoke 无报告）；`.txn.json` 注入点在基线上不可达——基线不写日志，注入未触发（`injection_reached=false`，操作正常完成；早期记录中该格子的 exit 1 是驱动脚本收尾缺陷：op 完成后落入 unknown-op 分支，非基线行为，已修正），其“FAIL: no journal protection”含义是“基线没有日志保护”，不是该点发生撕裂；revoke 报告改写点在基线上无 pending 报告。
- 旧套件：`test_safe_writes` 15 OK；`test_security_kpack` 66/0；`test_safe_writes_b2` 37 OK；`test_legacy_import_b2` 6 OK；`test_rc1a_fix2`（first-run 前置 runner，en_US.UTF-8）14/0。旧测试未改。

## P0-02 b4 续查：锁内重复判定与日志前滚（未关闭）

续查基线为 `b7ab78b`。P0-02 仍未关闭：本轮为修复侧自验，非独立验收。修复前反例证据为 `INDEPENDENT-VERIFICATION-b3.md` §4.1（SHA-256 cd6f138b…d5f8）及 `verify-clean-b3/evidence/retry-checks.{log,json}`：manifest 写入点前崩溃后，同命令重试返回退出 0 `{"ok":true,"duplicate":true}`，而 `.txn.json` 仍在、manifest 仍为 1。本轮另在 `b7ab78b` 干净克隆（`git clone --no-local` + detached checkout，目录 `b4-evidence/baseline-b7ab78b/`）上复制 `tests/test_txn_b4.py` 原样运行：16 项中 4 错误 + 1 失败（`baseline-test_txn_b4.log`；错误为 A/B manifest 崩溃重试与两个无崩溃重复用例——基线输出无 `recovered_journal`/`revision` 字段；失败为毒化日志的 promote 重复仍返回锁前成功——revoke 毒化日志在基线上已 fail-closed，靠锁前 `.txn.json` 预检；日志点重试用例在基线上也通过：注入退出发生在日志叶写入时，域文件无变化，重试正常完成，不构成缺陷证据）。

**b3 更正注记：** b2/b3 文中“拒绝路径不产生任何工件”与 export“自身不写域”是按内容计的说法。合法加锁的拒绝/读取路径仍可能创建 `.lock` 并前滚残存 `.txn.json`——文件系统并非完全未触；“export 不写域”指不添加自身内容，不指文件系统不变。历史原文保留，表述按此更正。

### B-16：锁外重复成功绕过恢复（已修，待独立复核）

b7ab78b 时 `cmd_promote` 锁外 `_promote_evaluate` 的 duplicate 分支与 `cmd_revoke` 锁外 REVOKED 分支在进入 `domain_txn` 前返回 `ok/duplicate`；崩溃于 manifest 写入前的重试因此报告成功而不恢复日志。修复（先恢复后判定）：任何成功结果不再在域锁前返回；重复只在 `domain_txn` 内、`recover_txn` 已运行且锁内重读行与 manifest 后报告。`domain_txn` 现在 yield 本次获取是否前滚了日志（同线程嵌套 yield False）；输出携带 `recovered_journal` 与锁内 `revision`。锁前拒绝（unit not found、admission 拒绝、QUARANTINED/REVOKED-for-promote、imported）不变：rc 2、零写入、不声称状态收敛，且因运行在恢复之前可能按恢复前状态判定（如某单位的 commit 日志仍 pending 时 promote 可答“unit not found”，直到任一 domain_txn 运行）——这是登记的边界而非成功声明，保留它使日志叶毒化时拒绝仍能作答（b2 `test_promote_refusal_paths`）。新增 fail-closed：日志不可验证或被毒化时，重复 promote 现在以 `WorkspacePathError` 失败而非报告成功；重复 revoke 在 b7ab78b 已因锁前对 `.txn.json` 的 `check_write_target` 拒绝，b4 仍拒绝（基线 `test_revoke_duplicate_poisoned_journal_fails_closed` 通过，非本轮新增修复）。

### 三态区分（任何文档不得合并）

1. **重复成功（无需恢复）：** 单位已 VALIDATED/REVOKED 且无 pending 日志：`duplicate:true, recovered_journal:false`，零写入。
2. **重试完成日志恢复：** 重试的 `domain_txn` 前滚了崩溃事务（`recovered_journal:true`），之后 manifest=日志化 revision、无 `.txn.json`。这只完成域事务。
3. **revoke 回归后完成：** 只有未崩溃的原始 revoke 到达此态——它在锁外运行 regress 子进程并把报告改写为 `status: complete`。重复 revoke 不运行 regress、不改写报告，只列出该 id 的 `regress_pending` 报告（`pending_reports`、`regress_status:"pending"`）；报告保留 `regress_pending` 作为“回归摘要从未捕获”的审计记录。操作者可运行 `autolearn regress --domain <d>` 重新校验，但那写自己的 regress 报告、不翻转 revoke 报告。（b5 更正：原 b4 静态限制“不检查 regress 子进程返回码”已在 b5 修复为 B-17，见下方 P0-02 b5 续修，失败/被拒绝时改写为 `status: regress_failed` 并返回非零。）

### b4 写入点登记表（promote/revoke 行更新）

| 入口 | 目标路径来源 | 信任边界 | 现有防护 | b4 修复方式 | 对应测试 |
|---|---|---|---|---|---|
| `cmd_promote`（重复判定） | 域 ID、知识 ID；`knowledge.jsonl`、`manifest.json` | 锁外评估可基于恢复前撕裂态 | b3 `_promote_evaluate` 锁内重判 | 锁前筛选只短路 refuse；duplicate 落入 `domain_txn`，前滚后锁内重读重判；输出 `recovered_journal` + 锁内 manifest revision | `RetryRecoveryTests.test_promote_retry_after_manifest_crash`、`JournalPointRetryTests.test_promote_retry_after_journal_point_crash`、`LegitDuplicateTests.test_promote_duplicate_no_crash`、`PoisonedJournalDuplicateTests.test_promote_duplicate_poisoned_journal_fails_closed` |
| `cmd_revoke`（重复判定） | 域 ID、命名空间知识 ID、`revoke-<kid>-<stamp>.json` 报告 | 同上 | b3 锁内 REVOKED 分支 | 删除锁外 REVOKED 提前返回；锁内重复分支只报告状态：锁内 manifest revision、`recovered_journal`、按既有叶名规则校验并 no-follow 读取的 `pending_reports`/`unreadable_reports`、`regress_status`；不跑 regress、不改写报告 | `RetryRecoveryTests.test_revoke_retry_after_manifest_crash`、`JournalPointRetryTests.test_revoke_retry_after_journal_point_crash`、`LegitDuplicateTests.test_revoke_duplicate_no_crash`、`PoisonedJournalDuplicateTests.test_revoke_duplicate_poisoned_journal_fails_closed` |

### 临时/未迁移写入点登记（b4 登记，未迁移）

| 写入点 | 路径来源 | 信任边界 | 防护 | 处置 |
|---|---|---|---|---|
| `bin/doctor.py` ~L195-197 `probe.pdf` write_bytes（及 pdftotext 的 probe.txt） | `tempfile.TemporaryDirectory(prefix="doctor-paper-")` | 系统临时目录，独占 mkdtemp 0700 | 独占随机目录名；非受管命名空间路径 | 未迁移；独占临时根内的普通写 |
| `bin/doctor.py` ~L226、~L275 媒体/视频探测 | TemporaryDirectory doctor-media-/doctor-video- | 同上 | 同上 | 未迁移 |
| `bin/doctor.py` ~L308 `base.mkdir(parents=True, exist_ok=True)` | `BASE.resolve()` 工作区基目录 | 工作区根 | 前两行对 `runs`/`domains` 做 `workspace_path` 校验，但 `base.mkdir` 仍是直接基目录创建动作 | 登记为基目录创建写点，不仅归入临时目录边界 |
| `bin/doctor.py` ~L309-325 工作区内 `.doctor-` 探测目录 | TemporaryDirectory(dir=base) | 工作区 | `atomic_write_text`（base=探测目录） | 独占临时目录内的受管写 |
| `core/hostcap.py` ~L101、`core/firstrun.py` ~L461 | 工作区内 TemporaryDirectory | 工作区 | 独占目录；不 rmtree 既有路径 | 登记 |
| `bin/check_isolation.py` ~L262 `dummy-answers.json` write_text | `tempfile.TemporaryDirectory(prefix="r5-grader-")` | 系统临时 | 独占 mkdtemp | 未迁移 |
| run.sh/脚本 shell TRACE 重定向、解释器 `__pycache__`、外部工具自身写（pdftotext、ffmpeg 等） | 工具控制 | 应用之外 | 应用层无 | 不覆盖；不声明 |

b2 共享助手测试覆盖助手层与部分入口，不是逐写入点 × 链接类型矩阵。

### B-15 处置：BOUNDED 残余风险（b4 不改代码，登记边界）

结论：b4 对 B-15 不做代码修改。run 状态不是事务：覆盖 checkpoint+ledger+events 及 step 内域提交（另一命名空间、另一把锁）的 run 日志属于重设计，超出本轮“不做新功能”的范围。记为残余风险，边界如下（全部 [STATIC]：`bin/autolearn.py` b7ab78b 源码阅读；未跑长任务、未执行付费调用）。

run 写入方与锁：`create_run`（contract/ledger/checkpoint 三个独立原子文件）；`cmd_step` 前奏（run 锁外、锁前 `_load_run`：in_progress 重排、恢复、cancelled→TERMINATED、预算耗尽、空队列检查点保存；cost-gate 拒绝先存 ledger 再存 checkpoint 再追加事件；lease.json 读/删/写）；`cmd_step` 主体（run `.lock` 内：重读、带 `in_progress` 存检查点、跑适配器（可有外部副作用）、commit_knowledge/link/counterexample（各自域 `domain_txn`）、存 ledger、存检查点、追加事件；异常处理在锁释放后重载并保存检查点）；`cmd_enqueue`、`cmd_cancel`、`cmd_expand`、`_apply_proposal`、`run_loop`（检查点保存、ledger/contract 篡改恢复、rounds.jsonl 追加、子进程）：无 run 锁；`record_decision`：`.decisions.lock`（与 run `.lock` 不同）下两个追加无日志；`cmd_finalize`：唯一另一个 run `.lock` 持有方，锁内加载判定——修复自身陈旧读，但不是 run 事务。

| # | 不一致 | 触发 | 用户如何察觉 |
|---|---|---|---|
| R1 | 条目被执行两次（适配器副作用或模型调用重复） | 适配器已跑、最终检查点未存时进程死亡；下一 step 重排 `in_progress` | `recovered` 事件“in-progress step … re-queued”（首次执行未写入 completed_steps，其 `step` 事件也在检查点保存之后，故不会出现两条记录）；若首次执行已提交知识，重跑时出现 `commit_duplicate` 事件 |
| R2 | 预算多计一步（保守：更早终止） | ledger 已存、检查点未存间死亡，再经 R1 | `ledger.used.steps` > `checkpoint.step_index`（无撕裂时两者相等：普通与 cost-gate 步均 +1） |
| R3 | 预算少计（首次执行的 steps/calls/executor_s 丢失） | 适配器已跑、ledger 未存间死亡，R1 重跑只计一次 | ledger 单独不可见；`recovered` 事件意味着计数器每次崩溃最多少计一次执行 |
| R4 | run 的 `knowledge_committed` 永久缺一个已在域中的单位 | commit_knowledge 域事务后、检查点保存前死亡；重执行时 commit 为 `duplicate` 且按 R5 规则不追加 | 有 run 创建但不在 `knowledge_committed` 的域行；finalize/report 的 goal 覆盖可能低报 |
| R5 | 审计缺口：状态变更已持久化但缺其事件 | b4 时 `checkpoint.json` 保存与随后的 `step`/`cost_gate_refused` 事件追加之间死亡（注：`commit_duplicate`、`commit_refused`、`knowledge_id_namespaced`、`test_linked_to_base` 等事件在最终保存前即写入，本项仅指 `step` 与 `cost_gate_refused` 两类事件；b5 已将此两类事件纳入 `_save_run_txn` 联合日志） | len(completed_steps) > `step`+`cost_gate_refused` 事件数 |
| R6 | 丢失更新：并发写者覆盖更新的 checkpoint/ledger（丢失 enqueue、丢失已完成步、cost-gate 对写回滚 ledger、in-flight step 覆盖 cancel 态） | 同一 run 上同时两个命令，如 run-loop 或另一 step 活跃时手动 step/enqueue/expand/cancel；单个 run-loop 顺序驱动其子进程不自竞 | step_index/ledger 不符、队列项缺失，或 `cancelled` 标记存在而检查点称 ACTIVE（标记仍阻止下一 step） |
| R7 | decisions.jsonl 有记录而无 DECISIONS.md 条目（或只有标题） | 两个追加之间死亡 | jsonl 行数 ≠ `## Round` 标题数 |
| R8 | 陈旧 lease.json | step 期间死亡 | 由 pid 活性检查处理；pid 复用可在过期（600 s）前阻塞 stepping |

未声明：超出 fsync 的断电顺序保证，或 run 文件构成一致快照的任何保证。用户指引：每个 run 只用一个驱动（不在同一 run 上并发命令）；任何崩溃后先按 R2/R5/R7 核对再依赖预算或审计完整性。

### B-14 读者边界（b4 措辞确认，无快照机制）

保证仅单文件原子替换；无版本快照或原子指针，也不声明。锁内域读者（先前滚日志再一致读知识+manifest）：export_pack（域目录存在时）、cmd_apply、及 commit/link/promote/quarantine/regress/revoke/import/counterexample/publish 的锁内重读。无锁内置域读者（b5 逐项核对补全；atomic_write_many 期间可见 `[new,old]`，或崩溃后至下一 domain_txn 前的撕裂态）：cmd_knowledge、cmd_expand（域前置依赖扫描）、cmd_audit、cmd_retest_pack、cmd_report（经 decision.load_committed_units）、decision.load_committed_units、cmd_step 的实践 id 命名读、promote/revoke/quarantine 的锁前拒绝筛选、`core/kpack.import_pack` 域锁前 `_read_manifest`（按 `expected_revision` 提前拒绝）、`core/domain.load_adapter`（无锁读 `manifest.json` 决定 stock 适配器 hint）、`adapters/generic_research._package_units` 与 `adapters/jrpg_orchestration._package_units`（无域锁读 `knowledge.jsonl`，经 eval/compare/评分可达）、`core/kpack.imported_passed_steps`（无锁读 `knowledge.jsonl`，可由 audit/retest-pack 调用），及外部工具。（b5 更正：`cmd_status` 读取 `runs/<id>` 的 contract/ledger/checkpoint/events，属于 B-15 无锁 run 读者，不列为直接无锁域读者。）跨命名空间：即使锁内读者也不快照 runs/ 或 seeds/——promote admission 用的 `_passed_step_index`/`_seed_index` 无 run 锁读 run 检查点与种子；export 的知识+manifest 快照不是 runs/seeds 或整包证据的快照；空域 `export_pack` 成功导出空包且不创建缺失域目录。取锁可创建 `.lock` 并前滚 pending 日志：“export 不写域”指不加自身内容，不指文件系统未触。

### b4 拒绝证据登记

b3/b4 拒绝用例在 `tests/test_txn_b4.py` 中以整棵临时工作区+哨兵的递归 lstat 快照重跑（类型、sha256、size、mode、mtime_ns、ino、nlink、链接目标；根目录 inode 本身不记录），前后必须完全相等；拒绝路径合法加锁的用例在 setup 中先跑一次空 `domain_txn` 预建 `.lock` 并在 docstring 声明。全树用例：`test_row_replaced_under_lock_refused`、`test_imported_from_inserted_under_lock_refused`、`test_many_from_non_holder_thread_refused`、`test_export_pack_bad_domain_id_writes_nowhere`（逐个坏 id）、`test_export_absent_domain_not_created`（export 输出 zip 导向快照外目录——创建该输出是合法写）、`test_promote_prelock_refusal_full_snapshot`、`test_revoke_unit_not_found_full_snapshot`，及两个毒化日志 fail-closed 用例。b2 拒绝用例（`tests/test_safe_writes_b2.py`）未升级：保留其原证据形式——哨兵 `_snap`（字节、sha256、mode、size、mtime_ns、ino、nlink）、选定文件 `_snap`、目录 `_listing`（仅名称与类型；清单不证明内容），按此登记而非声称为全树。

### b4 证据（仓库外 `~/workspace/autolearn/security-audit-work/b4-evidence/`）

- 新测试 `tests/test_txn_b4.py` 16 项：修复后 16/16 OK（`suite-test_txn_b4.log`）；`b7ab78b` 基线克隆上 4 错误 + 1 失败（`baseline-test_txn_b4.log`，明细见上）。
- `retry-matrix.json`（`retry_matrix.py` 生成）：promote/revoke × manifest/.txn.json 崩溃点——manifest 点：exit 73、重试 rc 0、duplicate、`recovered_journal:true`、manifest 2、无日志、revoke 报告仍 `regress_pending`；`.txn.json` 点：重试 rc 0、全新非重复完成、manifest 2、revoke 报告 `complete`。
- 旧套件：`test_safe_writes` 15 OK；`test_security_kpack` 66/0；`test_safe_writes_b2` 37 OK；`test_legacy_import_b2` 6 OK；`test_txn_b3` 25 OK；`test_rc1a_fix2`（first-run 前置 runner，en_US.UTF-8——first-run 的“no”回答按英文解析）14/0。旧测试未改。
- `tree_snapshot` 记录每个根下全部条目（lstat）；`test_export_absent_domain_not_created` 的 export 输出 zip 在快照之外的独立临时目录，因为创建该输出是合法写。

### b4 不在本轮范围（不变，不声称已修）

同 UID 攻击者（锁替换、挂载/目录迁移、检查后新增硬链接）——应用层设计无法抵抗，不声称消除全部 TOCTOU；GP-002 正式审计（加载通道只对 Muse 主代理存在，不由 Devin 执行，非修复缺口）；远端克隆/安装验收（无合规 GitHub 写批准通道，未推送任何东西）。run 级跨文件一致性见下方 b5 续修。

## P0-02 b5 续修（revoke complete 语义、B-15 事务化、B-14/文档准确化与 b2 全树拒绝证据）

> **轮次说明（历史章节与当前边界区分）**：本节记录 b5 当时的改动与自验结论；其中“所有 run 写入方统一获取 `domain_txn` / R6 关闭”等 b5 历史断言已被独立复验 b5/b6 反证并由下方 b6、b7 章节修正替代，现行边界以 b7 章节及 `FINDINGS.json` 为准。

### 必修缺口一：B-17 `cmd_revoke` 的 `complete` 语义（已修，待独立复核）

- **问题根因**：b4 独立复验（`INDEPENDENT-VERIFICATION-b4.md` §2、§4、§9）动态确认：未初始化工作区中真实 `regress` 子进程被 first-run 门禁以 rc 2 拒绝，但 `bin/autolearn.py:2478–2488` 未检查 `reg.returncode` 与 `summary` 合法性，仍把报告写成 `status: "complete"` 并返回 rc 0。
- **b5 修复**：`cmd_revoke` 现在严格检查 `reg.returncode == 0` 且 stdout 解析为 JSON dict 且 `summary` 不含 `"error"` 且 `validated`/`kept`/`demoted` 均为整数（非 bool），同时捕获子进程异常/超时。明确分离三种报告状态：
  1. **`complete`（regress 完成）**：仅当 `reg.returncode == 0` 且 summary 有效时写入 `status: "complete"`、`regress_returncode: 0`，返回 `ok: true`、rc `0`。
  2. **`regress_pending`（regress 结果未记录）**：随域撤回事务原子落盘；若在 regress 结果写回报告前进程退出则保留 `regress_pending`（只说明结果未记录，不证明 regress 从未启动或运行），重复 revoke 只报告状态（`pending_reports`、`regress_status: "pending"`），不重跑 regress、不改写报告。
  3. **`regress_failed`（regress 失败或被拒绝）**：first-run 门禁拒绝（rc 2）、非零退出、超时或畸形/错误 summary 时，域撤回本身已原子提交，但报告改写为 `status: "regress_failed"`、`regress_returncode` 与错误摘要，输出 `ok: false` 并返回非零退出码（透传 `reg_rc`，否则 1）。重复 revoke 区分 `failed_reports` 与 `regress_status: "failed"`，不重跑、不改写。
- **对应回归**：`tests/test_txn_b5.py::RevokeCompleteSemanticsTests`（未初始化工作区 first-run 拒绝 rc 2 + `regress_failed` + 哨兵不变；失败后重复 revoke 全树不变；畸形/错误/非零 regress 均 `regress_failed`；manifest 崩溃重试保留 `regress_pending`；真实 first-run 初始化对照 rc 0 + `complete` + `{validated:0,kept:0,demoted:0}`）。`tests/test_txn_b4.py` 中 4 个期望 `complete` 的 revoke 用例补齐真实 first-run 前置（未改任何测试期望）。

### 必修缺口二：文档准确性逐项核对与修正（7 项全部核对源码并修正）

1. **`FINDINGS.json` B-15 锁描述矛盾**：b4 `FINDINGS.json` 误写 `Only cmd_finalize holds the run lock`，与 `bin/autolearn.py` 中 `cmd_step` 主体持 `run_dir/.lock` 矛盾；已在 `FINDINGS.json` 更正并在全文档统一。
2. **`LIMITATIONS.md` §16 恢复指引精确化**：不再写“任意域命令跑一次即可恢复”，改为明列会进入 `domain_txn` 前滚恢复的入口（既有域的 `export-pack`、`apply`、`commit`、`regress`、`import-pack`、`publish` 及未锁前拒绝的 `promote`/`revoke`/`quarantine`）与不会触发恢复的入口（`knowledge`、`audit`、`retest-pack`、`expand`、`report` 及锁前拒绝的 `promote`/`revoke`/`quarantine`）。
3. **`cmd_status` 分类更正**：`cmd_status` 读 `runs/<id>` 下 `contract.json`/`ledger.json`/`checkpoint.json`/`events.jsonl`，不直接读域知识/manifest，归入 B-15 无锁 run 读者，不再列为无锁域读者。
4. **B-14 无锁内置域读者补全**（逐项核对源码）：补入 `core/kpack.import_pack`（域锁前 `_read_manifest` 按 `expected_revision` 提前拒绝）、`core/domain.load_adapter`（无锁读 `manifest.json` 决定 stock 适配器 hint）、`adapters/generic_research._package_units` 与 `adapters/jrpg_orchestration._package_units`（无域锁读 `knowledge.jsonl`，经 eval/compare/评分可达）、`core/kpack.imported_passed_steps`（无锁读 `knowledge.jsonl`，可由 audit/retest-pack 调用）。
5. **R5 泛化措辞收窄**：删去“事件总在保存之后”的泛化表述，明确 `commit_duplicate`、`commit_refused`、`knowledge_id_namespaced`、`test_linked_to_base` 等事件在最终保存前即写入，R5 仅对应 `step` 与 `cost_gate_refused` 两类事件（且 b5 已将其纳入 `_save_run_txn` 联合日志）。
6. **空域 export 措辞与 docstring 修正**：无域 `export_pack` 实际成功导出空包（写入显式输出路径），不是拒绝；已修正 `tests/test_txn_b4.py::test_export_absent_domain_not_created` docstring 与各文档措辞，保护结论严格限定为“未创建缺失域目录”。
7. **`bin/doctor.py:308` 基目录创建登记**：已在上方写入点表补明 `base.mkdir(parents=True, exist_ok=True)` 为工作区基目录创建动作。

### B-15 收口：run 级多文件写纳入 `domain_txn` 与联合日志（已修单 run 目录内写入，明确跨命名空间残余）

- **b5 代码改动**：
  - `bin/autolearn.py` 新增 `_save_run_txn(run_dir, *, ledger, ckpt, events, extra)`（在 `domain_txn(run_dir, base=BASE)` 内经 `atomic_write_many` 联合日志提交 `<run_dir>/.txn.json`）。
  - 所有 run 写入方统一获取 `domain_txn(run_dir, base=BASE)`：`cmd_step`（前奏+主体+异常处理全程持锁，normal 与 cost-gate 均联合提交 `ledger.json`+`checkpoint.json`+`events.jsonl`）、`cmd_enqueue`（`checkpoint.json`+`events.jsonl`）、`cmd_cancel`（`cancelled`+`checkpoint.json`+`events.jsonl`）、`cmd_expand`（可选 `backlog.md`+`checkpoint.json`+`events.jsonl`）、`_apply_proposal`（锁内重读+联合提交）、`cmd_finalize`（联合提交 `checkpoint.json`+`events.jsonl`）、`cmd_run_loop`（各检查点更新持锁并在派发子进程前释放）。
  - `core/decision.py::append_decision` 改用 `domain_txn(run_dir, base=_io.BASE)` 与 `atomic_write_many` 联合提交 `decisions.jsonl` + `DECISIONS.md`（通过 `_read_regular` 校验读取，不再使用单独 `.decisions.lock` 分别追加）。
- **已关闭风险**：R2（ledger 与 checkpoint 撕裂导致预算多计）、R5（`step`/`cost_gate_refused` 事件丢失）、R6（协作 run 写入方并发丢失更新）、R7（`decisions.jsonl` 与 `DECISIONS.md` 不一致）。
- **仍未修的具体残余与察觉方式**（单目录日志无法跨越外部副作用或双命名空间锁；未声称任何风险所有人已签署接受）：
  - **R1 / R3**：适配器已执行（可有外部副作用）至最终 `_save_run_txn` 之间崩溃时，下一 step 重排 `in_progress`（至少一次语义），并可能少计该次崩溃执行；察觉方式：`events.jsonl` 出现 `recovered` 事件（若首次已提交域知识则重试出现 `commit_duplicate`）。
  - **R4**：`commit_knowledge`（`domains/<d>/.lock`）完成后、run 检查点提交（`runs/<r>/.lock`）前崩溃，重试判 duplicate 时不补记 `knowledge_committed`；察觉方式：比对域知识行与 `checkpoint.knowledge_committed`。
  - **R8**：`lease.json` PID 复用在 600 s 过期前可拒绝新 step（协作活进程现同时受 `run_dir/.lock` 串行化）。
  - **无锁 run 读者**：`cmd_status`、`_passed_step_index` 仍无 run 锁，仅保证单文件原子替换。

### b5 写入点登记表（新增/变更入口）

| 入口 | 目标路径来源 | 信任边界 | b5 修复方式 | 对应测试 |
|---|---|---|---|---|
| `bin/autolearn.py::cmd_revoke` | `revoke-<kid>-<stamp>.json` | regress 子进程可能被门禁拒绝或失败 | 检查 `reg.returncode == 0` 与有效整数 summary；失败写 `status: "regress_failed"` 并返回非零 | `RevokeCompleteSemanticsTests`（4 项） |
| `bin/autolearn.py::cmd_step` / `cmd_enqueue` / `cmd_cancel` / `cmd_expand` / `_apply_proposal` / `cmd_finalize` / `cmd_run_loop` | `runs/<id>/{ledger.json,checkpoint.json,events.jsonl,cancelled,backlog.md,.txn.json,.lock}` | 多文件顺序写与锁外并发覆写 | 统一 `domain_txn(run_dir, base=BASE)` + `_save_run_txn`（`atomic_write_many`） | `RunTransactionTests`（6 项） |
| `core/decision.py::append_decision` | `runs/<id>/{decisions.jsonl,DECISIONS.md,.txn.json,.lock}` | 双文件顺序追加撕裂 | 改用 `domain_txn(run_dir)` + `_read_regular` + `atomic_write_many` 联合提交 | `RunTransactionTests.test_decision_crash_between_jsonl_and_md_rolls_forward`、`test_run_poisoned_journal_fails_closed_full_snapshot` |
| `core/transfer.py::freeze_corpus_snapshot` | 快照目标目录 `dest_abs` | 源含符号/硬链接时先建目录后拒绝留下残留 | `safe_mkdir(dest_abs)` 前预检全部源根与单链接普通文件，拒绝时零工件 | `B2FullTreeRefusalTests.test_b2_stage_and_explicit_and_transfer_refusals_full_snapshot` |

### b2 拒绝证据全树快照升级

`tests/test_txn_b5.py::B2FullTreeRefusalTests` 对部分 b2 拒绝场景升级了 `tree_snapshot(self.root)` 快照（并修复 `core/transfer.py::freeze_corpus_snapshot` 拒绝前先建目标目录的残留工件问题）；独立复验 b5（§6）指出其未覆盖全部 7 个 b2 拒绝类别，已于下方 b6 续修中逐类别补齐。原 `tests/test_safe_writes_b2.py`（37 项）未作改动。

## P0-02 b6 续修（V5-01/02/03 修复、b2 七类全树拒绝补齐与文档准确化）

独立复验 b5（`INDEPENDENT-VERIFICATION-b5.md` §4–§6、§9）动态反证了 b5 中“所有 run 写入方统一持锁 / R6 整体关闭 / 全部 b2 拒绝类别已升级全树快照”的强断言，并确认三个实质缺陷（V5-01、V5-02、V5-03）、七类 b2 拒绝快照缺口及多处文档不一致。b6 逐项修复如下（修复方自验，待独立复核）：

### 必修缺口一：V5-01 `log_event` 纳入 run `domain_txn`（已修，待独立复核）

- **根因**：`bin/autolearn.py::log_event` 直接 `append_jsonl(run_dir / "events.jsonl", rec)`，未取 `domain_txn(run_dir, base=BASE)`；与 `_save_run_txn` 整文件替换 `events.jsonl` 并发时，锁外追加的事件会被整文件替换覆盖丢失。
- **b6 修复**：`log_event` 改为在 `with domain_txn(Path(run_dir), base=BASE):` 内执行 `append_jsonl`（同线程嵌套重入不死锁，跨线程/跨进程经 `run_dir/.lock` 串行并在外层进入时前滚 `.txn.json`）。
- **回归证据**（`tests/test_txn_b6.py::V501LogEventUnifiedTests`）：复用 `verify-clean-b5/independent-checks.py` 同构屏障——`cmd_enqueue` 持锁读完 `events.jsonl` 后，`log_event` 线程被 `domain_txn` 阻塞直至 enqueue 释放锁，最终两条事件均保留；预提交可见对照确认事务提交前磁盘可见的 sentinel 在提交后不丢失；同线程重入不死锁；崩溃注入后 `log_event` 前滚 `.txn.json` 并追加事件；硬链接 `.txn.json` 时 `log_event` fail-closed 且全树快照不变。

### 必修缺口二：V5-02 `_integrity_check` 与其余内置 run 写者收口（已修并准确区分单文件/联合日志写，待独立复核）

- **`_integrity_check`**：全程纳入 `domain_txn(run_dir, base=BASE)`；锁内读取 `contract.json`/`ledger.json`（消除锁外读旧 ledger 覆写并发 `used` 计数器的竞争），并通过 `_save_run_txn` 联合日志提交恢复后的 `contract.json`/`ledger.json` 与 `contract_tamper_refused` 事件（损坏 JSON 分支仍恢复整份 frozen ledger，亦在锁内联合提交）。
- **其余内置 run 写者**：
  - `cmd_create_run`（含 `--force`）：`contract.json` + `ledger.json` + `checkpoint.json` + `events.jsonl`（`run_created`）在 `domain_txn(run_dir)` 内经 `_save_run_txn` 联合日志提交（`contracts/<cid>.json` 属不同命名空间，单文件 `atomic_write`）。
  - `cmd_run_loop` 初始化的 `frozen-contract.json` + `frozen-ledger.json`：并入初始化 `domain_txn(run_dir)`，与 `checkpoint.json` + `events.jsonl`（`loop_start`）经 `_save_run_txn` 联合日志提交。
  - `cmd_run_loop` 每轮 `rounds.jsonl` + `loop_round` 事件：在 `domain_txn(run_dir)` 内经 `_save_run_txn` 联合日志提交。
  - `cmd_eval`：`eval-<set>-<stamp>.json` + `eval` 事件在 `domain_txn(run_dir)` 内经 `_save_run_txn` 联合日志提交。
  - `cmd_decision_request` 与 `cmd_run_loop` 的 `decision-requests/round-N.json` + `decision_request` 事件：纳入 `domain_txn(run_dir)` 串行化；因 `decision-requests/` 为子目录而 `atomic_write_many` 仅支持单目录普通叶名，两者保持为锁内两次顺序原子写（若在两次写之间崩溃可留下请求文件而缺事件——登记为明确残余，不声称联合日志化）。
- **单文件写与联合日志写明确区分**：`log_event`、锁内单文件 `_save_checkpoint` 更新（`cmd_step` cancelled/queue_empty/in_progress、`cmd_run_loop` wall_exhausted/low_yield_streak）、`lease.json`（`cmd_step` 锁内）均为持 `domain_txn(run_dir)` 的单文件原子写，不走多文件日志；多文件更新走 `_save_run_txn` → `atomic_write_many`。
- **回归证据**（`tests/test_txn_b6.py::V502RunWritersUnifiedTests`）：复用 `independent-checks.py` 锁竞争对照证明主线程持 `domain_txn` 时 `_integrity_check` 阻塞不写，主线程递增 `used.steps` 释放锁后 `_integrity_check` 恢复 limits 且保留 `used.steps`；`_integrity_check`、`cmd_create_run`、`cmd_eval` 崩溃注入（exit 73）前滚收敛；`cmd_decision_request` 锁阻塞与毒化日志全树不变。

### 必修缺口三：V5-03 `cmd_run_loop` 初始化元数据回归（已修，待独立复核）

- **根因**：b5 在 `cmd_run_loop` 锁外给内存 `ckpt` 赋 6 个元数据字段后，锁内新增 `_load_run` 将其覆盖为旧磁盘对象。
- **b6 修复**：`hostcap_api.snapshot` 留在锁前避免持锁探测；锁内 `_load_run` 重读 `ckpt` 并读取 `contract.json`/`ledger.json` 后，重新赋予 `contract_fingerprint`、`executor_version`、`model_label`、`host_mode`、`host_degraded`、`hostcap_probed_at` 全部 6 字段，并连同 `frozen-contract.json`、`frozen-ledger.json`、`loop_start` 事件一次 `_save_run_txn` 提交。
- **回归证据**：复用 `verify-clean-b5/run-loop-metadata.py` 相同夹具（`tests/test_txn_b6.py::V503RunLoopMetadataTests` 及直接运行独立驱动），`rc=0`，`checkpoint.json` 本身包含全部 6 字段（`missing: []`），不以 `loop_start` 事件替代 checkpoint 元数据证据。

### 必修缺口四：b2 七类全树拒绝证据逐类补齐（已补，待独立复核）

`tests/test_txn_b6.py::B2SevenCategoryFullTreeRefusalTests` 为 `INDEPENDENT-VERIFICATION-b5.md` §6 指出的全部 7 个类别分别提供独立方法与紧随拒绝之后的 `tree_snapshot` 断言（与 b3/b4 同口径）：

1. 损坏日志：`hash_mismatch`、`version2`、`bad_json`、`bad_entry_name` 逐项全树快照不变。
2. 链接日志/导入五叶：`.txn.json` 的 symlink + hardlink，以及 `import_pack` 五叶（`manifest.json`、`knowledge.jsonl`、`imported_pack_evidence.json`、`.lock`、`.txn.json`）的完整 symlink + hardlink 矩阵，逐项全树快照不变。
3. explicit 输出：`write_explicit_text`/`write_explicit_bytes` 的 `symlink`、`dangling`、`hardlink`，每次拒绝后立即断言全树快照相等。
4. `export_pack` / `safe_copy_file` 拒绝：取得 `before` 后执行拒绝并立即比较（无覆盖 `before`）。
5. `bootstrap.layout_workspace` 布局链接拒绝：升级全树快照时发现原实现先建 `bin/` 再拒绝链接的 `core/`，已在 `bin/bootstrap.py::layout_workspace` 补齐全部 `CODE_DIRS`/`STATE_DIRS` 预检使拒绝零工件，并验证全树快照不变与合法对照。
6. ingest 拒绝产物：paper（`pdftotext` 产符号链接）与 video（`yt-dlp` 产符号链接字幕）均以 `UNREAD` 降级，明确区分合法回执输出（`seeds/<id>/seed.json`）与应受保护区域（`outside/` 哨兵及 `domains/`、`runs/`、`contracts/`、`holdout/` 全树快照完全不变）。
7. XML 助手 linked 目标：`blind/practice/build_practice_files.py` 与 `blind/practice/build_task5.py` 的 `_write_xml` 对 `symlink`/`dangling`/`hardlink` 均立即断言全树快照不变，附合法对照。

### b6 新增/变更写入点登记表

| 入口 | 目标路径来源 | 写入模式 | b6 变更 | 对应测试 |
|---|---|---|---|---|
| `bin/autolearn.py::log_event` | `runs/<id>/events.jsonl` | 锁内单文件追加（`domain_txn` + `append_jsonl`） | 纳入 `domain_txn(run_dir)`，消除与 `_save_run_txn` 的并发丢事件窗口（V5-01） | `V501LogEventUnifiedTests`（3 项） |
| `bin/autolearn.py::_integrity_check` | `runs/<id>/{contract.json,ledger.json,events.jsonl}` | 锁内多文件联合日志（`_save_run_txn`） | 全程持 `domain_txn(run_dir)`，锁内读改写保留 `used`，联合提交恢复与事件（V5-02） | `V502RunWritersUnifiedTests`（2 项） |
| `bin/autolearn.py::cmd_create_run` | `runs/<id>/{contract.json,ledger.json,checkpoint.json,events.jsonl}` | 锁内多文件联合日志（`_save_run_txn`） | 四文件纳入 `domain_txn(run_dir)` 联合提交（V5-02）；`contracts/<cid>.json` 仍跨目录单文件写 | `V502RunWritersUnifiedTests`（1 项） |
| `bin/autolearn.py::cmd_eval` | `runs/<id>/{eval-<set>-<stamp>.json,events.jsonl}` | 锁内多文件联合日志（`_save_run_txn`） | 评估文件与 `eval` 事件联合日志提交（V5-02） | `V502RunWritersUnifiedTests`（1 项） |
| `bin/autolearn.py::cmd_decision_request` / `cmd_run_loop` 决策请求 | `runs/<id>/decision-requests/round-N.json` + `events.jsonl` | 锁内顺序两次原子写（子目录不走联合日志） | 纳入 `domain_txn(run_dir)` 串行化，残余崩溃窗口已登记（V5-02） | `V502RunWritersUnifiedTests`（1 项） |
| `bin/autolearn.py::cmd_run_loop` 初始化与每轮记录 | `runs/<id>/{checkpoint.json,frozen-contract.json,frozen-ledger.json,rounds.jsonl,events.jsonl}` | 锁内多文件联合日志（`_save_run_txn`） | 锁内重读后保留 6 项初始化元数据（V5-03）并联合提交 frozen 副本；`rounds.jsonl`+`loop_round` 联合提交（V5-02）；单文件 `_save_checkpoint` 仍为锁内单文件原子写 | `V503RunLoopMetadataTests`（2 项） |
| `bin/bootstrap.py::layout_workspace` | `<ws>/{bin,core,adapters,blind,runs,...}` | 预检后 `safe_mkdir` + `safe_copy_file` | 预检全部目标目录为非链接目录，拒绝零工件 | `B2SevenCategoryFullTreeRefusalTests.test_b2_cat5_*` |

### B-15 / V5-01..03 残余处置总表

| 项 | 当前状态（修复侧，待独立复验） | 说明与察觉方式 |
|---|---|---|
| V5-01（`log_event` 并发丢事件） | 已修（待独立复验） | 纳入 `domain_txn(run_dir)`，与 `_save_run_txn` 串行化 |
| V5-02（`_integrity_check`、create/eval/frozen/rounds/decision-request） | 已修/定界（待独立复验） | 单目录多文件均已联合日志化；`decision-requests/round-N.json` 与 `events.jsonl` 为锁内顺序两次原子写（残余崩溃窗口已登记）；锁内单文件 `_save_checkpoint`/`log_event`/`lease.json` 明确区分 |
| V5-03（`cmd_run_loop` 初始化 6 元数据丢失） | 已修（待独立复验） | 锁内重读后重新合并 6 字段并随 `_save_run_txn` 落盘 |
| R1 / R3 / R4 / R8 与无锁 run 读者（b6 时仅列 `cmd_status`、`_passed_step_index`，b7 补全） | 仍未修（无风险所有人签署） | 跨命名空间/外部副作用/PID 复用/无锁读边界不变，详见下方 b7 补全清单 |
| B-14（无锁域读者与跨命名空间非快照） | 维持定界（未修全局快照） | b7 补入 `core/intent.scan_domains` 与 `core/transfer.freeze_corpus_snapshot`；`export_pack` 首次取锁可建 `.lock` 已同步至 docstring |

## P0-02 b7 续修（V6-01/V6-02 修复、B-14/B-15 读者清单补齐与文档准确化）

独立复验 b6（`INDEPENDENT-VERIFICATION-b6.md` §4、§6、§9 与 `verify-clean-b6/evidence/create-race.json`）动态确认 V6-01 与 V6-02，并静态确认 B-14/B-15 无锁读者清单遗漏及 5 处文档准确性缺口。b7 逐项修复如下（修复方自验，待独立复核）：

### 必修缺口一：V6-01 `cmd_create_run` 无 `--force` 并发覆盖（已修，待独立复核）

- **根因**：`bin/autolearn.py:323` 的 `run_dir.exists() and not args.force` 仅在 `safe_mkdir` 与 `domain_txn` 之前检查；两个并发 `force=False` 调用同时通过检查后，后到达锁内者直接写入全新 ledger/checkpoint，覆盖先完成者的创建与已完成的 `cmd_enqueue`。
- **b7 修复**：保留锁前快速拒绝（避免已有 run 目录时触发任何 mkdir/锁创建），并在 `with domain_txn(run_dir, base=BASE):` 内（已前滚任何待恢复 `.txn.json` 之后）增加锁内非存在复核：`if not args.force and any((run_dir / name).exists() for name in ("contract.json", "ledger.json", "checkpoint.json", "events.jsonl")): return 2`。无论先到者已完成创建+enqueue 还是在 `.txn.json` 落盘后崩溃（由后到者前滚恢复），后到 `force=False` 均返回 rc 2、零覆写。
- **回归证据**（`tests/test_txn_b7.py::V601CreateRunNoForceRaceTests`，2 项）：复用 `verify-clean-b6/create-race.py` 同构 `safe_mkdir` 屏障，确认 `creator-a` 创建并 enqueue 后，`creator-b`（`force=False`）返回 rc 2、A 的队列项与 `events.jsonl`（`["run_created", "enqueue"]`）与 `contracts/race-contract.json` 及整树快照均完整保留；另含 A 在 `events.jsonl` 前 `os._exit(73)` 崩溃后 B 前滚并拒绝（rc 2）对照。

### 必修缺口二：V6-02 `cmd_create_run --force` 毒化日志拒绝与跨目录写入范围（已修并准确收窄边界，待独立复核）

- **根因**：b6 中 `atomic_write(CONTRACTS / f"{c['contract_id']}.json", c)` 位于 `domain_txn(run_dir)` 之前；当 `runs/<id>/.txn.json` 被硬链接毒化时，`cmd_create_run(force=True)` 虽抛出 `WorkspacePathError` 且 `runs/<id>/` 与 `outside` 不变，但 `contracts/<cid>.json` 与 `contracts/` 元数据已被替换。
- **b7 修复**：在 `safe_mkdir(run_dir)` 之前对全部 `_RUN_LEAVES` 与 `contracts/<cid>.json` 执行 `check_write_target(..., base=BASE)` 预检，并将 `atomic_write(contract_path, c)` 移入 `with domain_txn(run_dir, base=BASE):` 且置于锁内非存在复核之后。由此，毒化 `.txn.json`（硬链接/符号链接/损坏 JSON）或毒化叶（硬链接 `checkpoint.json` 或 `contracts/<cid>.json`）均在首次写入前 fail-closed，整棵工作区树（含 `contracts/`、`runs/`、`outside`、哨兵）零变化。
- **逐入口写入范围说明（不以共享 helper 代替入口范围）**：`cmd_create_run` 涉及两个不同目录（`contracts/<cid>.json` 单文件 `atomic_write` 与 `runs/<id>/{contract.json,ledger.json,checkpoint.json,events.jsonl}` 的 `_save_run_txn` 联合日志）；注（b8 修正）：b7 当时对“毒化/并发拒绝时整树零写入”未限定 `.lock` 存在前提，独立复验 b7（V7-01）证实锁缺失+损坏日志会经 `safe_lock(O_CREAT)` 新增 `.lock`，现已由 b8 `check_txn_journal` 预检修复并精确限定前提（见下方 b8 章节）。若在 `atomic_write(contract_path, c)` 完成之后、`_save_run_txn` 写入 `.txn.json` 之前发生崩溃，仍存在跨目录非联合窗口（已由 b7 独立 exit73 动态证实并登记，不得把 V6-02/V7-01 毒化拒绝通过外推到此窗口）。
- **回归证据**（`tests/test_txn_b7.py::V602CreateRunForcePoisonRefusalTests`，2 项）：复用 `create-race.py` 毒化场景，验证 `.txn.json` 硬链接/符号链接/损坏 JSON 以及硬链接 `checkpoint.json`/`contracts/<cid>.json` 下 `tree_snapshot(self.root)`（含 `contracts/`）完全不变，附合法 `--force` 重建对照。

### 必修缺口三：B-14 内置无锁域读者清单补齐（静态核对源码）

- **锁内域读者（进入 `domain_txn` 前滚后读 `knowledge.jsonl`+`manifest.json`）**：`export_pack`（既有域）、`cmd_apply`（既有域），以及 `commit`/`link`/`promote`/`quarantine`/`regress`/`revoke`/`import`/`counterexample`/`publish` 的锁内重读。
- **内置无锁域读者（仅单文件原子替换语义，无全局快照）**：`cmd_knowledge`、`cmd_expand`（域前置扫描）、`cmd_audit`、`cmd_retest_pack`、`cmd_report`（经 `decision.load_committed_units`）、`decision.load_committed_units`、`cmd_step` practice 命名读、`promote`/`revoke`/`quarantine` 锁前拒绝筛选、`core/kpack.import_pack` 锁前 `_read_manifest`（`expected_revision` 提前拒绝）、`core/domain.load_adapter`（无锁读 `manifest.json` 决定 stock 适配器 hint）、`adapters/generic_research._package_units` 与 `adapters/jrpg_orchestration._package_units`（经 eval/compare/评分无锁读 `knowledge.jsonl`）、`core/kpack.imported_passed_steps`（经 audit/retest-pack 无锁读 `knowledge.jsonl`）、**`core/intent.py:126–170::scan_domains`**（经 `identify_domain`/`generate` 无域锁读 `knowledge.jsonl`）、**`core/transfer.py:164::freeze_corpus_snapshot`**（当 `domains` 作为语料根时逐文件复制，不取域快照锁——属语料抓取边界，不构成域一致快照），以及外部工具。

### 必修缺口四：B-15 无锁 run 读者清单补齐（静态核对源码）

- **内置无锁 run 读者（仅单文件原子替换语义；写回时的部分锁内重读可避免丢失更新，但不能把此前无锁计算变成一致读）**：
  - `cmd_status`（读 `runs/<id>/{contract,ledger,checkpoint,events}`）
  - `cmd_report`（`bin/autolearn.py:2722` 直接 `_load_run`、读 `eval-*.json` 与 `rounds.jsonl`）
  - `_passed_step_index`（扫描 `runs/*/checkpoint.json`）
  - `core/kpack._collect_passed_steps`（`core/kpack.py:218` 无 run 锁扫描 `runs/*/checkpoint.json`）
  - `_rebuild_tests_for_unit`（`bin/autolearn.py:2018` 无 run 锁扫描 `runs/*/checkpoint.json`）
  - `cmd_run_loop` 主循环锁外 `_load_run`（`:2984`/`:2996`/`:3043` 等）
  - `cmd_eval`（`:2604`）、`cmd_submit_proposal`（`:1716`）等锁前 `_load_run`
  - `core/transfer.py::freeze_corpus_snapshot`（当 `runs` 作为语料根时逐文件复制，不取 run 锁）

### 必修缺口五：文档准确性 5 项修正（逐项核对源码）

1. **`log_event` 归类修正**：`core/ioutil.py:326–334::append_text` 采用 `O_APPEND` + 文件 `flock` + `write`/`flush`/`fsync`，不是单文件原子替换（rename），也不走日志重放；新 run 锁只解决与 `_save_run_txn` 整文件替换并发时的丢事件窗口。`FINDINGS.json` 与 `LIMITATIONS.md` §16 已将 `log_event` 从“单文件原子写”拆出，单列为“锁内单文件追加（非原子 rename）”。
2. **`LIMITATIONS.md` §16 `publish` 条件修正**：无 `--approved` 提前返回仅适用于 `publish PUBLISHED`；`publish CANDIDATE` 无 `--approved` 会进入 `domain_txn`（`bin/autolearn.py:2657`）。
3. **`REPRODUCTION-REPORT.md` b6 证据归属修正**：明确 b6 新测试对 `cmd_decision_request` 仅覆盖锁竞争与毒化拒绝，对 `rounds.jsonl`+`loop_round` 仅覆盖正常成功与毒化拒绝，不包含那两类的崩溃前滚注入；独立验证 b6 另行补充了 `rounds` 崩溃前滚通过证据，并动态证实 `decision_request` 存在请求文件在而事件缺的崩溃窗口。
4. **历史 b5 断言与当前章节区分**：已在 b5 章节显式标注其过强断言（“所有 run 写者 / R6 关闭”）已被 b6/b7 修正替代；`FINDINGS.json` 不再以“completed for built-in single-run-directory writers”掩盖 V6-01 或跨目录/子目录残余。
5. **`FINDINGS.json` `follow_up.open` 补齐**：纳入 V6-01/V6-02（b7 已修待独立复验）以及独立 exit73 证实的 `decision-requests/round-N.json` + `decision_request` 事件两次写崩溃残余。

### b7 新增/变更写入点与残余处置总表

| 项 | 写入模式 / 边界 | 当前状态（修复侧，待独立复验） | 对应测试 / 察觉方式 |
|---|---|---|---|
| V6-01（`cmd_create_run` 无 `--force` 并发覆盖） | `domain_txn(run_dir)` 锁内非存在复核 | 已修（待独立复验） | `tests/test_txn_b7.py::V601CreateRunNoForceRaceTests`（2 项，复用 `create-race.py` 屏障） |
| V6-02（`cmd_create_run --force` 毒化日志前改 `contracts/`） | 预检 `check_write_target` + `contracts/<cid>.json` 移入 `domain_txn` 锁内存在性复核后 | 已修并收窄跨目录边界（待独立复验） | `tests/test_txn_b7.py::V602CreateRunForcePoisonRefusalTests`（2 项，整树含 `contracts/` 不变 + 合法对照）；跨目录崩溃窗口已登记 |
| V5-01 / V5-02 / V5-03 | 见 b6 表；`log_event` 明确为锁内追加非原子 rename | b6 独立复验在限定范围内成立 | `test_txn_b6` 17/17 + `INDEPENDENT-VERIFICATION-b6.md` §2–§3 |
| 请求文件 + `decision_request` 事件两次写窗口 | `decision-requests/round-N.json` 与 `events.jsonl` 锁内顺序两次写 | 未修残余（无风险所有人签署） | 独立 exit73 已证实可留下请求文件而缺事件 |
| R1 / R3 / R4 / R8 与 B-15 无锁 run 读者（完整清单） | 跨命名空间/外部副作用/PID 复用/无锁读 | 未修残余（无风险所有人签署） | 清单已补齐；R1/R3 看 `recovered`/`commit_duplicate`，R4 比对域与 `knowledge_committed` |
| B-14 无锁域读者（含 `intent.scan_domains`、`transfer.freeze_corpus_snapshot`） | 单文件原子替换，无全局快照 | 维持定界（清单已补齐） | 见上方 B-14 清单与语料抓取边界 |

## P0-02 b8 续修（V7-01/V7-02 修复、读者边界细化与残余收口）

独立复验 b7（`INDEPENDENT-VERIFICATION-b7.md` §3–§5、`verify-clean-b7/evidence/`）动态确认两项新边界缺口（V7-01、V7-02）与文档细化项，并重证实跨目录/子目录崩溃残余。b8 逐项修复与收口如下（修复方自验，待独立复核）：

### 必修缺口一：V7-01 损坏 journal 且锁缺失时，拒绝不再创建 `.lock`（已修并精确限定前提，待独立复核）

- **根因**：b7 中 `domain_txn` 先调用 `safe_lock(run_dir / ".lock")`（`O_CREAT`）取得锁，随后才由 `recover_txn` 校验 `.txn.json`；当 `run_dir` 存在损坏 `.txn.json` 且 `.lock` 缺失时，`cmd_create_run(force=True)` 虽抛 `WorkspacePathError` 且合同/状态/哨兵不变，但新增了 `runs/<id>/.lock` 并修改了 `runs/<id>` 目录元数据（`INDEPENDENT-VERIFICATION-b7.md` §3、`journal-corrupt-no-lock`）。
- **b8 修复**：在 `core/ioutil.py` 新增只读预检函数 `check_txn_journal(dir, *, base=None)`（`O_NOFOLLOW` + 单链接常规文件检查 + JSON/schema/SHA-256 校验，不创建任何文件），在 `bin/autolearn.py::cmd_create_run`（`safe_mkdir` 之前）与 `core/ioutil.py::domain_txn`（`safe_lock` 之前）均先调用 `check_txn_journal`，同时保留锁内 `recover_txn` 的权威校验与前滚。
- **精确写入边界与前提（不再使用无前提绝对措辞）**：
  - 静态存在损坏/硬链接/符号链接 `.txn.json` 时，无论 `.lock` 存在或缺失，`cmd_create_run(force=True)` 与 `domain_txn` 均在创建 `.lock` 之前 fail-closed，全树快照（含 `.lock` 仍不存在、`run_dir` 目录元数据、`contracts/`、`outside/`、哨兵）零变化。
  - 若在预检通过之后、进入 `safe_lock` 之前存在并发/恶意修改 `.txn.json` 且原 `.lock` 缺失，`safe_lock(O_CREAT)` 仍会先创建 `.lock` 再由锁内 `recover_txn` 拒绝（同 UID 恶意替锁/并发毒化属已排除模型）。
- **回归证据**（`tests/test_txn_b8.py::V701NoLockPoisonJournalRefusalTests`，3 项）：覆盖无 `.lock` 下损坏 JSON/硬链接/符号链接 `.txn.json` 拒绝全树零变化（`.lock` 不存在）、已有 `.lock` 毒化对照、无 `.lock`/有 `.lock` 合法 `--force` 重建对照，以及直接 `domain_txn` 无 `.lock` 损坏日志拒绝对照。

### 必修缺口二：V7-02 `cmd_decision_request` 移除锁前 `_load_run`，确保有效 journal 可到达恢复（已修，待独立复核）

- **根因**：`bin/autolearn.py:1697` 在进入 `domain_txn(run_dir, base=BASE)` 前调用 `_load_run(args.run)` 并丢弃读取结果、只取 `run_dir`；当真实 `create` 在 `events.jsonl` 写入前崩溃（exit 73）留下合法 `.txn.json` 而 `ledger.json` 尚未落盘时，直接调用 `cmd_decision_request` 会在到达 `domain_txn` 前抛 `FileNotFoundError(ledger.json)`（`verify-clean-b7/prelock-reader-probe.py`），且该前置读未列入 b7 读者清单。
- **b8 修复**：将 `bin/autolearn.py:1698` 改为 `run_dir = _run_dir(args.run)`（与 `cmd_enqueue`/`cmd_cancel` 一致），仅校验路径与 `_RUN_LEAVES`、不读取 run 状态文件；真正 `_load_run(args.run)` 仅在 `domain_txn(run_dir, base=BASE)` 前滚 `.txn.json` 之后执行。
- **回归证据**（`tests/test_txn_b8.py::V702DecisionRequestRecoveryRouteTests`，2 项）：复用 `prelock-reader-probe.py` 同一对照——真实 `cmd_create_run` 子进程在 `events.jsonl` 写入前 `os._exit(73)` 留下 `.txn.json` 且无 `ledger.json`，立即调用真实 `cmd_decision_request` 返回 rc 0、前滚恢复 `ledger.json`/`events.jsonl`、写出 `decision-requests/round-1.json` 并追加 `decision_request` 事件，哨兵不变；另附无 `.lock` 损坏日志拒绝零写入对照。

### 必修缺口三：文档准确性细化（逐项核对源码）

- **B-14 历史文件兼容读取单列**：`core/kpack.py:318–335::imported_passed_attestations` 无域锁读取历史文件 `imported_passed_steps.json`，经 `imported_passed_steps`（`:338`）与 `imported_test_ok`（`:366`）调用；当前 `import_pack` 将证据写入 `imported_pack_evidence.json`，故此项为历史文件兼容读取边界，已在 `FINDINGS.json` B-14、`LIMITATIONS.md` §16 与本节单列，不声称与当前 journal 存在新的动态 torn-state 漏洞。
- **B-15 读者清单与 b7 五项修正复核**：`cmd_decision_request` 锁前 `_load_run` 已在 b8 移除并说明；其余 B-15 无锁 run 读者清单与 b7 的五项文档修正（`log_event` 锁内追加归类、`publish PUBLISHED` 提前返回限定、b6 测试证据归属、b5 历史强断言限定、`follow_up.open`）均经核对保留、无回退。

### b8 变更写入点与残余处置总表

| 项 | 写入模式 / 边界 | 当前状态（修复侧，待独立复验） | 对应测试 / 察觉方式 |
|---|---|---|---|
| V7-01（损坏/链接 `.txn.json` 且无 `.lock` 时创建 `.lock`） | `check_txn_journal` 只读预检前置到 `safe_mkdir` / `safe_lock` 之前；保留锁内 `recover_txn` | 已修并限定前提（待独立复验） | `tests/test_txn_b8.py::V701NoLockPoisonJournalRefusalTests`（3 项：无锁/有锁毒化拒绝全树不变 + 合法 `--force` 对照 + 直接 `domain_txn`） |
| V7-02（`cmd_decision_request` 锁前 `_load_run` 阻断恢复） | 锁前改为 `_run_dir(args.run)`，仅在 `domain_txn` 前滚后读状态 | 已修（待独立复验） | `tests/test_txn_b8.py::V702DecisionRequestRecoveryRouteTests`（2 项：exit73 留 `.txn.json` 缺 `ledger.json` 后恢复成功 + 损坏日志无锁拒绝） |
| V6-01 / V6-02（既有 `.lock`） | 见 b7 表 | b7 独立复验在限定协作锁/已有 `.lock` 范围内成立 | `test_txn_b7` 4/4 + `INDEPENDENT-VERIFICATION-b7.md` §2–§3 |
| `cmd_create_run` 跨目录崩溃窗口（`contracts/<cid>.json` vs `runs/<id>/`） | 两目录非联合写；b7 独立 exit73 证实可留下新全局合同与旧 run 合同且无 `.txn.json` | 未修残余（无风险所有人签署；不得把 V6-02/V7-01 毒化拒绝外推到此窗口） | `verify-clean-b7/extra-probes.py::cross_directory_crash` |
| `decision-requests/round-N.json` + `decision_request` 事件两次写窗口 | 锁内顺序两次写，子目录不走联合日志 | 未修残余（无风险所有人签署） | b6/b7 独立 exit73 均已证实可留下请求文件而缺事件 |
| B-15 R1 / R3 / R4 / R8 与剩余无锁 run 读者 | 跨命名空间/外部副作用/PID 复用/无锁读（`cmd_decision_request` 已移出，其余 8 类仍在） | 未修残余（无风险所有人签署） | 完整清单见 `LIMITATIONS.md` §16；R1/R3 看 `recovered`/`commit_duplicate`，R4 比对域与 `knowledge_committed` |
| B-14 无锁域读者（含 `intent.scan_domains`、`transfer.freeze_corpus_snapshot`、`kpack.imported_passed_attestations`） | 单文件原子替换，无全局快照 | 维持定界（清单已补齐并单列历史兼容读取） | 见 `LIMITATIONS.md` §16 与 `FINDINGS.json` B-14 |
