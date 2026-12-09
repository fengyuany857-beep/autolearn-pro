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
