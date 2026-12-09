# 复现与证据报告

## 证据边界

基线：`6e4d23ea8440fdb3fdfe740d2ff4e337909d50f5`。本次基线证据为实际源码和 Git 跟踪树，不是动态漏洞利用。没有执行任意代码、路径越界、网络边界探测、资源耗尽或依赖安装的漏洞复现。后续负向测试仅针对修复分支的防御拒绝，在隔离临时目录中使用无害数据。没有接触外部研发树或冻结发布包。

## 基线最小证据

| 项目 | 触发前提 | 只读核实及观察 |
|---|---|---|
| P0-01 | 编程适配器收到实践任务或带测试的单位 | `git show HEAD:adapters/programming.py`（在基线时）：两个执行点把拼接的 Python 文本交给子进程；没有 OS 隔离调用。临时目录仅是工作目录。 |
| P0-02 | 导入含外部种子或目标域标识的包 | `git show HEAD:core/kpack.py`：构造本地种子及域路径时未验证标识或归属；首个目录创建早于最终写入前检查。未向文件系统提供越界数据。 |
| P1-01 | ZIP 来自外部，清单需与实际成员一致 | 同一源码中，从 `checks.append` 到 `return` 可见数量检查没有参与 verdict；ZIP 名去重及自报文件迭代不是白名单。 |
| P1-02 | 单位自报已验证，导入轻量或完整包 | 同一源码中，降级依赖非空的 `missing`，并非导入时强制执行；完整包的凭证也从同一未认证输入读取。 |
| P1-03 | 普通用户照 README 运行示例或使用旧 Bootstrap | `git show HEAD:examples/minimal-run/run.sh` 和 `git show HEAD:bin/bootstrap.py` 可见脚本代答以及独立安装分支；未运行旧安装入口。 |
| P1-04 | 已初始化，随后依赖缺失或计划发生变化 | `git show HEAD:core/firstrun.py`：提前返回、更新版本记录及两种决策不对称的运行检查可见。 |
| P1-05 | 普通 `repo/examples/minimal-run` 布局，或自定义示例输出位置 | `git ls-tree -r HEAD -- examples/minimal-run dependencies.json` 确认清单在仓库根目录；脚本向上三级，越过根目录一级。只读检查旧删除逻辑，未执行。 |

扩展发现的前提、范围及证据位置见 `SECURITY-AUDIT.md` 与 `FINDINGS.json`。`C-01`、`C-02` 直接由 `git ls-files blind holdout` 和 `git ls-files '*LICENSE*' '*COPYING*' '*NOTICE*'` 核实；发布权属及内容来源不能由测试替代。

## 修复后的可审阅证据

修复前后代码差异以 PR 和 `git diff 6e4d23ea8440fdb3fdfe740d2ff4e337909d50f5 HEAD` 为准。实际执行的防御回归、合法对照、未执行事项及限制见 `REGRESSION-REPORT.md`。未验证项没有被计入通过。

## P0-02 续查证据

- **修复前的残余缺陷：** `df4845c` 中 `bin/autolearn.py:718–720,786–833` 仅检查域目录后构造叶名，`core/ioutil.py:203–207` 的追加打开未拒绝符号链接。前提为操作员调用已授权本地 commit，且目标域知识文件被替换为符号链接。独立验证观察到退出 0 且域外哨兵被追加；此次没有重放。报告 SHA-256 为 `57c901dabbf58e229c328786d69cb7cde360254b25297fbb125bcb489e126459`，原日志 `local-leaf-final.log` SHA-256 为 `9061cd5a34de03c97b8771a4750e2b3110e2e6da7499d36a49a0afa206c7f60b`。原件留在独立验证目录。
- **原始导入类问题：** `main` 的证据仍仅为静态；未动态重放旧导入代码。不把续查的本地 commit 独立观测冒充原始导入行为的动态确认。
- **修复差异：** `git diff df4845cefe0fcd95737c7867ddce108b348d1d20 HEAD`。`core/ioutil.py` 提供描述符访问层，`bin/autolearn.py` 的 `commit_knowledge` 在写入前预检三类叶节点，导入与本地状态迁移采用统一替换路径。`tests/test_safe_writes.py` 仅对修复版本做拒绝和正常使用断言，验证哨兵内容、哈希和必要元数据，而非仅查退出码。未覆盖的入口和残余竞争见 `SECURITY-AUDIT.md`。

## P0-02 b2 续查证据

- **修复前行为：** 仅引用独立验证目录中的 `INDEPENDENT-VERIFICATION.md` 及 `verify-clean/evidence/local-leaf-final.log`（SHA-256 见上文）；本轮未在旧提交重放越界写入，也未动态重放旧导入代码。
- **b2 修复差异：** `git diff df4845cefe0fcd95737c7867ddce108b348d1d20 HEAD`。`core/ioutil.py` 增加 `domain_txn`（`.lock` flock + 进程内重入 + `recover_txn` 前滚）、`atomic_write_many`（`.txn.json` 日志）、`safe_stage_dir`/`import_staged_file`/`write_explicit_*`/`safe_copy_file`；`core/kpack.py:import_pack` 三文件在域锁内日志化提交；`bin/autolearn.py` 全部域读改写进入 `domain_txn`；第三方工具输出改入独占暂存目录，仅单链接普通文件产物被导入。
- **无害构造验证：** `tests/test_safe_writes_b2.py` 在临时目录中注入日志写入后、首条替换后、日志删除前三个崩溃点，下一域操作前滚至一致态；损坏/链接日志拒改文件并留待复核；四个进程混合 `import_pack` 与 `commit_knowledge` 后修订数==成功操作数、无 `.txn.json`/`.autolearn-*` 残留。pdftotext/yt-dlp/ffmpeg 均由替身模拟；写符号链接产物的恶意替身被拒。拒绝判断为哨兵字节+哈希+元数据与目录清单不变，不单看退出码。
- **旧格式包：** `tests/test_legacy_import_b2.py` 用无害自造 ZIP 验证 format_version<1/缺失拒绝、`VALIDATED` 降为 `CANDIDATE`、路径样式种子/知识 ID 与越界成员名拒绝、`seeds/`、`runs/` 零写入、包内容绝不按成员名落地。
- **未覆盖：** 未重放越界写入；未测真实断电、竞态目录迁移、同 UID 恶意对等进程、第三方工具自身沙箱。修复侧验证不是 Muse 独立验收。

## P0-02 b3 续查证据

- **修复前行为：** 引用独立验证目录 `INDEPENDENT-VERIFICATION-b2.md`（SHA-256 dd844139…5477642）及 `verify-clean-b2/`；本轮另在 `305f2a0` 干净克隆（`git clone --no-local` + detached checkout，目录 `b3-evidence/baseline-305f2a0/`）上复制 `tests/test_txn_b3.py` 原样运行：25 项中 22 失败 / 3 通过（`baseline-test_txn_b3.log`），未改测试断言。通过项为同线程嵌套事务、合法晋升、不存在域不被创建——这些行为在基线上本就成立。
- **逐入口崩溃矩阵：** `b3-evidence/crash_matrix.py`（生成 `cm_child.py`）以真实子进程包裹 `core.ioutil.atomic_write_text`、在指定叶写入点 `os._exit(73)`，对 commit/_link_passed_test_to_base/promote/regress/revoke（外加 revoke 报告改写点）× {.txn.json, manifest.json} 逐一复现，结果写入 `crash-matrix.json`。baseline：manifest 点全部撕裂（知识已变、manifest revision 未增、regress/revoke 无报告）；`.txn.json` 点注入不可达（基线无日志，`injection_reached=false`，op 正常完成 exit 0；早前记录中的 exit 1 为驱动脚本收尾缺陷，非基线行为）。fixed：11/11 PASS，崩溃在日志落盘前留全部旧状态、落盘后下一域操作前滚至完整新状态。
- **无害构造验证：** `tests/test_txn_b3.py` 全部使用临时目录与无害夹具（计数器文件、无证据声称、合成 FACT 双源单位、手工撕裂行）；线程用例带 join 超时，失败即失败不挂起；锁内换行钩子只改写 `knowledge.jsonl` 行内容。未重放任何越界写入。
- **未覆盖：** 未测真实断电、竞态目录迁移、同 UID 恶意对等进程、runs/seeds 跨命名空间一致性（B-15）、真实长任务/付费动作。修复侧验证不是 Muse 独立验收。

## P0-02 b4 续查证据

- **修复前行为：** `b7ab78b` 中 `cmd_promote` 锁外 `_promote_evaluate` 的 duplicate 分支与 `cmd_revoke` 锁外 REVOKED 分支在进入 `domain_txn` 前返回 `ok:true, duplicate:true`。独立验证 `INDEPENDENT-VERIFICATION-b3.md` §4.1（SHA-256 cd6f138b…d5f8）及 `verify-clean-b3/evidence/retry-checks.{log,json}` 动态确认：manifest 写入点前 `os._exit` 后，同命令重试返回退出 0 且 `.txn.json` 仍在、manifest 仍为 1。本轮未在旧提交重放越界写入；基线对照为 `b7ab78b` 干净克隆（`git clone --no-local` + detached checkout，`b4-evidence/baseline-b7ab78b/`）上复制 `tests/test_txn_b4.py` 原样运行：16 项中 4 错误 + 1 失败（`baseline-test_txn_b4.log`；错误为两个 manifest 崩溃重试用例与两个无崩溃重复用例——基线重复输出无 `recovered_journal`/`revision`；失败为毒化日志 promote 重复仍返回锁前成功；日志点重试在基线上也通过——注入发生在日志叶写入时、域文件无变化，非缺陷证据）。
- **b4 修复差异：** `git diff b7ab78bb18c66839bfc9288a472812da266d1004 HEAD`。`core/ioutil.py` 的 `domain_txn` yield 本次获取是否前滚了日志；`cmd_promote` 锁前筛选只短路拒绝，重复落入 `domain_txn` 前滚后锁内重判；`cmd_revoke` 删除锁外 REVOKED 提前返回，锁内重复分支只报告状态（锁内 revision、`recovered_journal`、按既有叶名规则 no-follow 读取的 `pending_reports`/`unreadable_reports`/`regress_status`），不跑 regress、不改写报告；毒化/不可验证日志上的重复 promote 改为 `WorkspacePathError` fail-closed（重复 revoke 在基线已由锁前 `check_write_target` 拒绝）。锁前拒绝不变（rc 2、零写入、可按恢复前状态判定——登记的边界，非成功声明）。
- **三态区分：** 重复成功（`recovered_journal:false`，零写入）≠ 重试完成日志恢复（`recovered_journal:true`，仅完成域事务）≠ revoke 回归后完成（只有原始 revoke 在锁外跑 regress 并把报告改写 `complete`；重复 revoke 列出 `regress_pending` 报告而不翻转它；原始 revoke 置 `complete` 不检查 regress 子进程返回码——未变静态限制）。操作者可运行 `autolearn regress --domain <d>` 重新校验，但其写自己的 regress 报告。
- **无害构造验证：** `tests/test_txn_b4.py` 全部使用临时目录与无害夹具；崩溃注入只在受管写点 `os._exit(73)`；拒绝断言为整棵工作区+哨兵的递归 lstat 快照（类型/sha256/size/mode/mtime_ns/ino/nlink/链接目标）完全相等，非仅退出码；b2 拒绝用例未升级，保留哨兵 `_snap`/目录 `_listing` 证据形式并登记。
- **未覆盖：** 未测真实断电、竞态目录迁移、同 UID 恶意对等进程、run 级跨文件一致性（b4 时 B-15 按 BOUNDED 残余登记；b5 已将单 run 目录多文件写纳入事务，见下）、runs/seeds 跨命名空间读取（B-14 读者边界）、真实长任务/付费动作。修复侧验证不是 Muse 独立验收。

## P0-02 b5 续查证据

- **修复前行为（以独立复验 b4 为准，未重放旧漏洞）：** `INDEPENDENT-VERIFICATION-b4.md` §2、§4、§9 与 `verify-clean-b4/` 动态确认：未初始化工作区中 `cmd_revoke` 的真实 `regress` 子进程被 first-run 门禁以 rc 2 拒绝，但 `cmd_revoke` 未检查返回码仍写 `status: "complete"` 并返回 rc 0。b4 同时确认 B-15 单 run 目录多文件写未事务化、b2 拒绝用例未升级全树快照，以及 7 项文档准确性错误。
- **b5 修复差异：**
  - `bin/autolearn.py::cmd_revoke`：校验 `regress` 子进程 `returncode == 0` 与有效整数 summary；失败/被拒绝时写 `status: "regress_failed"`、`regress_returncode`、错误摘要并返回非零 rc；重复 revoke 区分 `pending_reports`/`failed_reports`/`unreadable_reports` 与 `regress_status`。
  - `bin/autolearn.py` + `core/decision.py`（B-15）：b5 历史改动将 `cmd_step`/`cmd_enqueue`/`cmd_cancel`/`cmd_expand`/`_apply_proposal`/`cmd_finalize`/`cmd_run_loop` 检查点更新与 `append_decision` 纳入 `domain_txn(run_dir, base=BASE)` 与 `atomic_write_many`（注：b5 当时对“所有 run 写入方”的过强断言已被独立复验 b5/b6 反证，见下方 b6/b7 章节）。
  - `core/transfer.py::freeze_corpus_snapshot`：全树拒绝快照升级时发现其拒绝前已创建目标目录，补齐预检使拒绝零工件。
- **无害构造与崩溃/并发注入证据：** `tests/test_txn_b5.py`（14 项）使用全新临时目录与无害哨兵，覆盖：未初始化 revoke 遭 first-run 拒绝（rc 2、`regress_failed`、哨兵不变）、失败后重复 revoke 全树不变、畸形/错误/非零 regress、manifest 崩溃（exit 73）重试保留 `regress_pending`、真实 first-run 初始化对照（rc 0、`complete`）；`cmd_step`（cost-gate/normal）、`cmd_cancel`、`append_decision` 崩溃点（exit 73）后下一操作前滚收敛、12 线程并发 `cmd_enqueue` 零丢失、毒化 run `.txn.json` 全树不变；全部 b2 拒绝类别的全树 lstat+SHA-256 快照验证。
- **仍未覆盖：** 真实断电、存储故障、同 UID 恶意替锁/挂载/目录迁移/检查后新增硬链接、B-15 跨命名空间/外部副作用残余（R1/R3/R4/R8）、B-14 无锁读者快照、远端克隆/安装验收（无推送审批通道）、GP-002 正式审计、LICENSE/权属/盲测封存。修复侧验证不是独立验收。

## P0-02 b6 续查证据

- **修复前行为（以独立复验 b5 为准，未重放旧漏洞）：** `INDEPENDENT-VERIFICATION-b5.md` §4–§6 与 `verify-clean-b5/`（`independent-checks.json`、`run-loop-metadata-b4.json`/`b5.json`）动态确认：
  - V5-01：`log_event` 锁外追加与 `cmd_enqueue` 整文件替换并发导致 sentinel 丢失（`event_visible_before_txn_commit=true`, `lost_sentinel=true`）。
  - V5-02：`_integrity_check` 锁外写（`integrity_write_completed_while_other_thread_holds_run_lock=true`）及 `cmd_create_run`/`cmd_eval`/`cmd_decision_request`/`cmd_run_loop`（frozen 副本、`rounds.jsonl`+`loop_round`）未纳入统一锁或联合日志。
  - V5-03：`cmd_run_loop` 锁内 `_load_run` 覆盖内存 `ckpt` 导致 6 项初始化元数据全部缺失。
  - b2 拒绝证据缺口：原 7 个拒绝类别未逐项具备有效全树快照断言；且 `bin/bootstrap.py::layout_workspace` 拒绝前先建 `bin/` 目录留下残留工件。
- **b6 修复差异：**
  - `bin/autolearn.py`：`log_event` 纳入 `domain_txn(run_dir)`；`_integrity_check`、`cmd_create_run`、`cmd_eval`、`cmd_run_loop`（初始化 6 元数据 + frozen 副本、`rounds.jsonl`+`loop_round`）纳入 `domain_txn(run_dir)` + `_save_run_txn`；`cmd_decision_request` 与 `cmd_run_loop` 决策请求纳入 `domain_txn(run_dir)`（子目录顺序两次原子写，残余窗口已登记）。
  - `bin/bootstrap.py`：`layout_workspace` 预检全部目标目录使拒绝零工件。
  - `core/kpack.py`：`export_pack` docstring 补明首次取锁可创建 `.lock`。
- **无害构造与崩溃/并发注入证据：** `tests/test_txn_b6.py`（17 项）复用 b5 独立验证的屏障/锁竞争/元数据对照夹具，验证：V5-01 屏障阻塞+预提交可见不丢+崩溃前滚+毒化日志不变；V5-02 `_integrity_check` 锁阻塞+保留 `used`+崩溃前滚、`cmd_create_run` 与 `cmd_eval` 崩溃前滚与毒化拒绝、`cmd_decision_request` 锁阻塞与毒化拒绝（不含崩溃前滚注入）、`rounds.jsonl`+`loop_round` 正常成功与毒化拒绝（不含崩溃前滚注入）；V5-03 6 字段在 `checkpoint.json` 全部存在；b2 全部 7 类逐类紧邻全树快照不变（ingest 区分合法回执与受保护区）。另注：独立验证 b6（`INDEPENDENT-VERIFICATION-b6.md` §2）独立补充了 `rounds.jsonl` 的 exit73 崩溃前滚通过证据，并动态证实 `decision_request` 两次写窗口下 exit73 可留下请求文件而缺事件（该独立证据不倒填为 b6 修复侧已测项）。
- **仍未覆盖：** 真实断电、存储故障、同 UID 恶意替锁/挂载/目录迁移/检查后新增硬链接、B-15 残余（R1/R3/R4/R8、`decision-requests/round-N.json` 与 `events.jsonl` 崩溃窗口、无锁 run 读者）、B-14 无锁域读者与跨命名空间快照、长任务/真实付费副作用/全部插件、远端克隆/安装验收、GP-002 正式审计、LICENSE/权属/盲测封存。修复侧验证不是独立验收。

## P0-02 b7 续查证据

- **修复前行为（以独立复验 b6 为准，未重放旧漏洞）：** `INDEPENDENT-VERIFICATION-b6.md` §4 与 `verify-clean-b6/evidence/create-race.json` 动态确认：
  - V6-01：`cmd_create_run` 无 `--force` 的存在性检查位于 `safe_mkdir` 与 `domain_txn` 之前；在 `safe_mkdir` 屏障下，并发 B 覆盖 A 已完成的创建与 enqueue（`no_force_b_overwrote_completed_enqueue=true`，queue 变空，events 为 `[run_created, enqueue, run_created]`）。
  - V6-02：`cmd_create_run(force=True)` 遇到硬链接毒化 `.txn.json` 时虽拒绝且 `runs/<id>/` 与 `outside` 不变，但取锁前已替换 `contracts/race-contract.json` 并改变 `contracts/` 元数据（`poison_force_changed_entries` 记录这两项）。
- **b7 修复差异：** `bin/autolearn.py::cmd_create_run` 在 `safe_mkdir` 前对全部 `_RUN_LEAVES` 与 `contracts/<cid>.json` 执行 `check_write_target(..., base=BASE)`，在 `domain_txn(run_dir)` 内前滚后复核 `not args.force` 非存在条件（若已有任一核心 run 文件则返回 rc 2 零覆写），并将 `atomic_write(contract_path, c)` 移入 `domain_txn(run_dir)` 且置于该存在性复核之后。
- **无害构造与并发/崩溃/全树拒绝证据：** `tests/test_txn_b7.py`（4 项）使用全新临时目录与无害哨兵：
  - 复用 `verify-clean-b6/create-race.py` 同构 `safe_mkdir` 屏障：A 创建+enqueue 后放行 B（`force=False`），B 返回 rc 2，A 的队列项、`events.jsonl`（`["run_created", "enqueue"]`）、`contracts/race-contract.json` 与整树快照均不变。
  - A 在 `events.jsonl` 写入前 `os._exit(73)` 崩溃后，并发 B（`force=False`）前滚 A 的日志并拒绝（rc 2），A 的合同与事件完整保留。
  - 毒化 `.txn.json`（硬链接/符号链接/损坏 JSON）及硬链接 `checkpoint.json`/`contracts/<cid>.json` 下 `cmd_create_run(force=True)` 全部 fail-closed，`tree_snapshot(self.root)`（含 `contracts/`、`runs/`、`outside`、哨兵）完全不变；附合法 `--force` 重建对照。
- **仍未覆盖：** `cmd_create_run` 在 `atomic_write(contracts/<cid>.json)` 与 `_save_run_txn` 写入 `.txn.json` 之间的跨目录崩溃窗口、真实断电/存储故障、同 UID 恶意替锁/挂载/目录迁移/检查后新增硬链接、B-15 残余（R1/R3/R4/R8、请求+事件两次写窗口、完整无锁 run 读者）、B-14 无锁域读者与跨命名空间快照、长任务/真实付费副作用/全部插件、远端克隆/安装验收、GP-002 正式审计、LICENSE/权属/盲测封存。修复侧验证不是独立验收。

## P0-02 b8 续查证据

- **修复前行为（以独立复验 b7 为准，未重放旧漏洞）：** `INDEPENDENT-VERIFICATION-b7.md` §3–§4 与 `verify-clean-b7/` 动态确认：
  - V7-01（`journal-corrupt-no-lock`）：在保留损坏 `.txn.json` 且移除 `.lock` 的 run 上调用真实 `cmd_create_run(force=True)`，虽抛 `WorkspacePathError` 且合同/状态/哨兵不变，但 `safe_lock(O_CREAT)` 新增了 `runs/<id>/.lock` 并改变目录元数据。
  - V7-02（`prelock-reader-probe.py`）：真实 `cmd_create_run` 在 `events.jsonl` 写入前 `os._exit(73)` 留下合法 `.txn.json` 且缺失 `ledger.json`；立即调用 `cmd_decision_request` 时，锁前 `_load_run(args.run)` 抛 `FileNotFoundError(ledger.json)`，未能到达 `domain_txn` 恢复入口。
  - 跨目录崩溃窗口（`extra-probes.py::cross_directory_crash`）与请求/事件两次写窗口（`independent-checks.py`）均由 exit73 再次证实。
- **b8 修复差异：**
  - `core/ioutil.py` 新增只读预检 `check_txn_journal(dir, *, base=None)`，在 `domain_txn` 调用 `safe_lock` 前与 `bin/autolearn.py::cmd_create_run` 调用 `safe_mkdir` 前预检 `.txn.json`（保留锁内 `recover_txn`）。
  - `bin/autolearn.py::cmd_decision_request` 将锁前 `_load_run(args.run)` 改为 `_run_dir(args.run)`，仅在 `domain_txn` 前滚后读取 run 状态。
- **无害构造与崩溃/拒绝证据：** `tests/test_txn_b8.py`（5 项）使用全新临时目录与无害哨兵：
  - V7-01：无 `.lock` 下损坏 JSON/硬链接/符号链接 `.txn.json` 触发 `cmd_create_run(force=True)` 均抛 `WorkspacePathError`，`tree_snapshot(self.root)`（含 `.lock` 仍不存在、`run_dir` 元数据、`contracts/`、`outside/`、哨兵）完全不变；另含已有 `.lock` 毒化对照、无 `.lock`/有 `.lock` 合法 `--force` 重建对照，以及直接 `domain_txn` 无 `.lock` 损坏日志拒绝对照。
  - V7-02：真实 `cmd_create_run` 子进程在 `events.jsonl` 前 `os._exit(73)` 留下 `.txn.json` 且缺 `ledger.json`，立即调用真实 `cmd_decision_request` 返回 rc 0、前滚恢复 `ledger.json` 与 `events.jsonl`、写出 `decision-requests/round-1.json` 并记录 `decision_request` 事件，哨兵不变；另含无 `.lock` 损坏日志拒绝对照。
- **仍未覆盖：** `cmd_create_run` 跨目录崩溃窗口（`contracts/<cid>.json` 与 `runs/<id>/`，已由 b7 exit73 证实，不得把 V6-02/V7-01 毒化拒绝外推到此窗口）、`decision-requests/round-N.json` + `events.jsonl` 两次写崩溃窗口、B-15 R1/R3/R4/R8 与剩余无锁 run 读者、B-14 无锁域读者与跨命名空间快照、预检后并发毒化竞态/同 UID 恶意替锁/挂载/目录迁移/检查后新增硬链接、真实断电与存储故障、长任务/真实付费副作用/全部插件、远端克隆/安装验收、GP-002 正式审计、LICENSE/权属/盲测封存。修复侧验证不是独立验收。
