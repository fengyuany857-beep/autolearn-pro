# 加固回归记录

本报告只记录修复侧验证，不是 Muse 的独立验收。状态和现场观测与既往的 RC1 测试记录分开。

## 已记录的第一轮防御回归

- `python3 tests/test_security_kpack.py`：52 个检查通过。包含三个随仓 ZIP 合法对照、严格校验的负向检查、完整包降级及诊断归档、版本修订冲突、工作区内的无害链接拒绝、编程适配器拒绝、首次启动的同意/拒绝/无效输入/回执过期/重新配置，以及示例的非 TTY 拒绝。首次启动分支的依赖探测以本地替身验证，未运行真实安装。
- 已编辑 Python 文件经 `py_compile` 检查；`bash -n examples/minimal-run/run.sh`、`git diff --check` 均通过。
- 实际 PTY 从当前检出运行示例，三个独立工作区的提示均输入“否”。本地学习执行了第一段暂停（`SEGMENT_END`）和恢复；全量导入 6 行、其中 3 行降级，第二次导入无冲突且均已存在；篡改内容因 `knowledge.jsonl` 哈希不符拒绝（退出 2）。回归未重跑包内断言。可见的 15 题夹具仅用于评分器冒烟：样例满分 / 错误答案 0 分不作为能力证据。
- 手工 CLI 对照：`CANDIDATE` 文件提交成功，直接声称 `VALIDATED` 和直接晋升已导入行均被拒绝。显式 `--workspace` 的探测输出匹配目标路径，与继承环境指定的另一临时工作区区分。

## 续跑防御回归（a2）

- `python3 tests/test_security_kpack.py`：66 通过、0 失败。使用无外网的独立网络命名空间、只读源码快照和临时 HOME；防御测试只使用无害输入，不在基线重放漏洞。PTY 测试确认实际显示提示、三次无效回答后正常退出 2，且未解锁工作区。
- 当前检出按示例 README 运行 `bash run.sh`：在真实 PTY 中为三个临时工作区分别选择“否”，脚本退出 0。学习在 `SEGMENT_END` 暂停，恢复后到达 `GOAL_COVERED`；完整知识包导入 6 行、3 行降级，篡改包因哈希不符拒绝（退出 2）。显式 `--workspace` 和冲突的 `AUTOLEARN_BASE` 同时设置时，种子只写入指定工作区。
- `git archive 6e4d23e` 导出的基线检出中，`sha256sum -c HASHES.sha256` 为 147/147，清单指纹与基线一致。没有访问外部冻结包。
- 既有 `python3 tests/test_rc1a_fix2.py` 在可写的隔离副本中：10 通过、4 失败（G3、G4a、G4b、G5）。这些旧调用没有先初始化工作区，被 `compare`/`eval`/`grade-live` 的 first-run 门禁拒绝；不能据此判定这些 CLI 路径已通过回归。未改动该测试。

## 未作为通过计入的检查

- 既有 `tests/test_*.py` 未能整体作为隔离套件运行。多个测试含开发机路径、依赖外部材料或安装行为，并假定旧的信任及安装语义。未改旧断言使其变绿；测试隔离和基线/新兼容性矩阵需要单独完成。
- 用户真实手工安装不同 Python/OS 上的第三方依赖、外部服务可用性、长时并发、断电与崩溃恢复、网络地址控制、私有数据端到端防泄露与真实宿主提示注入尚无通过证据。
- 外部冻结包不在本工作区读写范围。基线检出的清单 147 项均核对通过；修改的代码没有冒充基线哈希。ZIP 及历史发布资产不重新打包。
- 未验证第三方材料再分发权、完整历史和所有包内内容。未获 Muse 独立复核，不建议合并、重新冻结或公开发布。

## P0-02 续查（修复侧）

- `python3 tests/test_safe_writes.py`：15 个用例通过。覆盖受管文件创建/追加/替换的合法对照、本地 commit 知识文件的叶符号链接与硬链接、上级目录链接、锁文件、回归的 manifest 硬链接、越界路径拒绝、暂存名碰撞、模拟重命名失败后的原文件与重试，以及四个协作进程的 80 条完整追加记录。拒绝断言包含内容、哈希和必要文件元数据，而非只检查退出码。
- 本轮首轮修改后既有 `test_security_kpack.py` 为 66/66，通过的旧用例未删减。最终固定提交的克隆结果、环境和交付状态单列在仓库外结果文件；本节不把工作树验证称为干净克隆或独立验收。
- 没有在旧提交上重放越界写入。独立验证的原始观测只覆盖其实际运行的本地 commit 路径；原导入问题的旧行为是静态证据。新增防御用例没有证明各命令的完全故障恢复，也未测试真实断电、竞态目录迁移、跨文件并发一致性或第三方工具输出。
- 执行器写入层之外的入口及逐入口测试缺口见 `SECURITY-AUDIT.md`。P0-02 仍为 BLOCKED，不能据此合并、冻结或发布。

## b2 防御回归（修复侧，仍非独立验收）

- `python3 tests/test_safe_writes.py`：15/15 通过（b1 层回归无删减）。
- `python3 tests/test_security_kpack.py`：66 通过、0 失败。
- `python3 tests/test_safe_writes_b2.py`：37/37。覆盖日志三崩溃点前滚、损坏/链接日志拒绝、域并发提交、导入拒绝矩阵（链接叶、链接域目录、修订冲突、坏包）、逐入口写入矩阵（ingest local/paper/video/audio、bootstrap、export_pack、import_pack、freeze_corpus_snapshot、intent/doctor --out/grade_* json_out、XML 助手、check_isolation 复制、commit/promote/regress/revoke/quarantine/publish/finalize）。替身工具均为无害模拟，无真实网络或外部二进制。
- `python3 tests/test_legacy_import_b2.py`：6/6。旧格式/缺失版本拒绝、v1 降级与域级证据归档、路径样式 ID 与越界成员名拒绝、工作区外哨兵不变。
- `tests/test_rc1a_fix2.py`：经外部 runner（复制自独立验证方的 `legacy-initialized.py`，指向 d0ba2c9 干净克隆；先以真实 `first-run` 初始化工作区再原样运行旧测试，未改断言）为 14 通过 0 失败；不经 runner 为 10 通过 4 失败（G3/G4a/G4b/G5，first-run 门禁拒绝），与 b1 基线一致。
- 以下旧套件失败在修复前后逐项相同，属环境性（缺 `blind/sealed`、`release/` 路径、first-run 门禁、网络），**不构成双向证据**：`test_immunity_r4`、`test_r5`、`test_r6a`、`test_r8b`、`test_rc1d`、`test_runtime_r4`（门禁拒绝）；`test_r8a`、`test_rc1v_fix`、`test_rc1gate`、`test_rc1a`（缺 sealed/release 资产）；`test_rc1b`（fixture FileNotFoundError）；`test_rc1c` 2 失败；`test_rc1f` 14/15；`test_rc1f_fix` 4 失败；`test_r6_c1` 7 失败；`test_rc1a_fix` 13 通过 10 门禁失败。`test_r7a`、`test_r7b`、`test_remediation` 通过（remediation 曾因 first-run 网络验证超时出现一次性 flake，复跑全过）。
- `git diff --check` 与 `python3 -m json.tool FINDINGS.json` 通过；提交前清理全部 `__pycache__`。
- 未在旧提交上重放越界写入；拒绝断言以哨兵+清单快照为准，非仅退出码。

## b3 防御回归（修复侧，仍非独立验收）

- `python3 tests/test_txn_b3.py`：25/25 通过（新增；线程串行化与重入归属、非持有线程 atomic_write_many 拒绝、逐入口崩溃矩阵、撕裂态调和、锁内 admission 重判、加锁读者前滚、非法域 ID 零写入）。
- `python3 tests/test_safe_writes.py`：15/15；`python3 tests/test_security_kpack.py`：66 通过 0 失败；`python3 tests/test_safe_writes_b2.py`：37/37；`python3 tests/test_legacy_import_b2.py`：6/6。
- `tests/test_rc1a_fix2.py`：经外部 runner（`b3-evidence/legacy-initialized.py`，复制自 `verify-clean-b2` 并仅改根路径指向本仓库；LC_ALL/LANG=en_US.UTF-8）为 14 通过 0 失败。
- 基线对照：`305f2a0` 干净克隆上同一份 `test_txn_b3.py` 为 22 失败 / 3 通过（`baseline-test_txn_b3.log`）。
- `git diff --check` 与 `python3 -m json.tool FINDINGS.json` 通过；提交前清理全部 `__pycache__`。
- 未在旧提交上重放越界写入；崩溃注入只用 `os._exit` 于受管写点。P0-02 不关闭：修复侧验证非独立验收，远端干净克隆与安装验收未执行。

## b4 防御回归（修复侧，仍非独立验收）

- `python3 tests/test_txn_b4.py`：16/16 通过（新增；A/B manifest 崩溃同命令重试恢复、C 日志点重试如实记录、D 无崩溃合法重复零写入、E 合法首跑、F 毒化日志 fail-closed、G 全树快照拒绝矩阵）。
- `python3 tests/test_safe_writes.py`：15/15；`python3 tests/test_security_kpack.py`：66 通过 0 失败；`python3 tests/test_safe_writes_b2.py`：37/37；`python3 tests/test_legacy_import_b2.py`：6/6；`python3 tests/test_txn_b3.py`：25/25。
- `tests/test_rc1a_fix2.py`：经外部 runner（`b4-evidence/legacy-initialized.py`，复制自 `b3-evidence`；LC_ALL/LANG=en_US.UTF-8——first-run 的“no”回答按英文解析，C.UTF-8 下无效回答退出）为 14 通过 0 失败。
- 基线对照：`b7ab78b` 干净克隆上同一份 `test_txn_b4.py` 为 16 项中 4 错误 + 1 失败（`baseline-test_txn_b4.log`）。
- `git diff --check` 与 `python3 -m json.tool FINDINGS.json` 通过；提交前清理全部 `__pycache__`。
- 证据路径：仓库外 `~/workspace/autolearn/security-audit-work/b4-evidence/`（套件日志 `suite-*.log`、`retry-matrix.json`、基线克隆与日志、runner）。

## b5 防御回归（修复侧，仍非独立验收）

- `python3 tests/test_txn_b5.py`：14/14 通过（新增；A 组 revoke `complete`/`regress_pending`/`regress_failed` 三态与 first-run 门禁拒绝及初始化对照；B 组 B-15 run 级多文件崩溃前滚、12 线程并发 enqueue、毒化 run 日志 fail-closed；C 组全部 b2 拒绝类别的全树内容哈希+元数据快照）。
- 既有套件全部保留并通过：
  - `python3 tests/test_safe_writes.py`：15/15 OK
  - `python3 tests/test_security_kpack.py`：66 passed / 0 failed
  - `python3 tests/test_safe_writes_b2.py`：37/37 OK（未改）
  - `python3 tests/test_legacy_import_b2.py`：6/6 OK
  - `python3 tests/test_txn_b3.py`：25/25 OK
  - `python3 tests/test_txn_b4.py`：16/16 OK（4 个期望 `complete` 的 revoke 用例补齐真实 `first-run` 夹具前置，未改任何断言期望；修正 `test_export_absent_domain_not_created` 的不准确 docstring）
  - `tests/test_rc1a_fix2.py`（真实 first-run 前置 runner，en_US.UTF-8）：14 passed / 0 failed
- 证据路径：仓库外 `~/workspace/autolearn/security-audit-work/b5-evidence/`（套件日志 `suite-*.log`、`SHA256SUMS`、runner）。
- 未在旧提交上重放越界写入；崩溃注入只用 `os._exit` 于受管写点。P0-02 不关闭：修复侧验证非独立验收，远端干净克隆与安装验收未执行。

## b6 防御回归（修复侧，仍非独立验收）

- `python3 tests/test_txn_b6.py`：17/17 通过（新增；A 组 V5-01 `log_event` 屏障串行化/预提交保留/重入/崩溃前滚/毒化日志不变；B 组 V5-02 `_integrity_check` 锁阻塞与保留 `used`/崩溃前滚、`cmd_create_run`/`cmd_eval` 崩溃前滚、`cmd_decision_request` 锁阻塞与毒化不变；C 组 V5-03 `cmd_run_loop` 6 项初始化元数据对照与 `rounds.jsonl`+`loop_round` 联合提交；D 组 b2 全部 7 个拒绝类别逐类紧邻全树 lstat+SHA-256 快照）。
- 既有套件全部保留并通过（未修改任何旧测试期望）：
  - `python3 tests/test_safe_writes.py`：15/15 OK
  - `python3 tests/test_security_kpack.py`：66 passed / 0 failed
  - `python3 tests/test_safe_writes_b2.py`：37/37 OK
  - `python3 tests/test_legacy_import_b2.py`：6/6 OK
  - `python3 tests/test_txn_b3.py`：25/25 OK
  - `python3 tests/test_txn_b4.py`：16/16 OK
  - `python3 tests/test_txn_b5.py`：14/14 OK
  - `tests/test_rc1a_fix2.py`（真实 first-run 前置 runner，en_US.UTF-8）：14 passed / 0 failed
- 独立元数据对照脚本复用：`python3 verify-clean-b5/run-loop-metadata.py <repo>` 输出 `rc: 0`，6 字段全部存在，`missing: []`。
- 证据路径：仓库外 `~/workspace/autolearn/security-audit-work/b6-evidence/`（套件日志 `suite-*.log`、`run-loop-metadata-b6.json`、`SHA256SUMS`、runner）。
- 未在旧提交上重放越界写入；崩溃注入只用 `os._exit` 于受管写点。P0-02 不关闭：修复侧验证非独立验收，远端干净克隆与安装验收未执行。

## b7 防御回归（修复侧，仍非独立验收）

- `python3 tests/test_txn_b7.py`：4/4 通过（新增；A 组 V6-01 复用 `verify-clean-b6/create-race.py` 同构 `safe_mkdir` 屏障验证并发无 `--force` 不覆写已完成 enqueue，以及创建崩溃 exit73 后并发无 `--force` 前滚并拒绝；B 组 V6-02 验证 `.txn.json` 硬链接/符号链接/损坏 JSON 与硬链接 `checkpoint.json`/`contracts/<cid>.json` 下 `cmd_create_run(force=True)` fail-closed 且整树含 `contracts/` 快照不变，附合法 `--force` 重建对照）。
- 既有套件全部保留并通过（未修改任何旧测试期望）：
  - `python3 tests/test_safe_writes.py`：15/15 OK
  - `python3 tests/test_security_kpack.py`：66 passed / 0 failed
  - `python3 tests/test_safe_writes_b2.py`：37/37 OK
  - `python3 tests/test_legacy_import_b2.py`：6/6 OK
  - `python3 tests/test_txn_b3.py`：25/25 OK
  - `python3 tests/test_txn_b4.py`：16/16 OK
  - `python3 tests/test_txn_b5.py`：14/14 OK
  - `python3 tests/test_txn_b6.py`：17/17 OK
  - `tests/test_rc1a_fix2.py`（真实 first-run 前置 runner，en_US.UTF-8）：14 passed / 0 failed
- 证据路径：仓库外 `~/workspace/autolearn/security-audit-work/b7-evidence/`（套件日志 `suite-*.log`、`SHA256SUMS`、runner）。
- 未在旧提交上重放越界写入；崩溃注入只用 `os._exit` 于受管写点。P0-02 不关闭：修复侧验证非独立验收，远端干净克隆与安装验收因无审批通道仍阻塞。

## b8 防御回归（修复侧，仍非独立验收）

- `python3 tests/test_txn_b8.py`：5/5 通过（新增；A 组 V7-01 验证无 `.lock` 下损坏 JSON/硬链接/符号链接 `.txn.json` 拒绝时整树零变化且 `.lock` 仍不存在、已有 `.lock` 毒化对照、无/有 `.lock` 合法 `--force` 对照及直接 `domain_txn` 无 `.lock` 拒绝；B 组 V7-02 验证真实 `create` exit73 留 `.txn.json` 且缺 `ledger.json` 时 `cmd_decision_request` 完成前滚恢复并返回 rc 0，以及无 `.lock` 损坏日志拒绝）。
- 既有套件全部保留并通过（未修改任何旧测试期望）：
  - `python3 tests/test_safe_writes.py`：15/15 OK
  - `python3 tests/test_security_kpack.py`：66 passed / 0 failed
  - `python3 tests/test_safe_writes_b2.py`：37/37 OK
  - `python3 tests/test_legacy_import_b2.py`：6/6 OK
  - `python3 tests/test_txn_b3.py`：25/25 OK
  - `python3 tests/test_txn_b4.py`：16/16 OK
  - `python3 tests/test_txn_b5.py`：14/14 OK
  - `python3 tests/test_txn_b6.py`：17/17 OK
  - `python3 tests/test_txn_b7.py`：4/4 OK
  - `tests/test_rc1a_fix2.py`（真实 first-run 前置 runner，en_US.UTF-8）：14 passed / 0 failed
- 证据路径：仓库外 `~/workspace/autolearn/security-audit-work/b8-evidence/`（套件日志 `suite-*.log`、`SHA256SUMS`、runner）。
- 未在旧提交上重放越界写入；崩溃注入只用 `os._exit` 于受管写点。P0-02 不关闭：修复侧验证非独立验收，远端干净克隆与安装验收因无审批通道仍阻塞。
