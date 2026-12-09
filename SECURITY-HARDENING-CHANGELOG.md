# RC1 安全加固变更

这是一条待验收的安全修复分支。未变更版本号或重新冻结发布包；`HASHES.sha256`、随仓 ZIP 和历史示例日志均保留基线字节。

| 对应项 | 变更 | 用户影响与残余风险 |
|---|---|---|
| P0-01 | `adapters/programming.py` 移除提交代码与已存断言的执行；实践拒绝，存储测试不可用，评估不报告实践成功。 | 无受信隔离就不运行程序；普通非编程机械实践保留。显式安装的宿主插件是可信代码，不在该约束之内。 |
| P0-02 / A-01 | `core/ioutil.py`、`core/domain.py`、`core/kpack.py` 与 CLI 使用受管标识符、路径归属和链接检查；本地插件只在明确的适配器路径查找，包提示只选随仓适配器。 | 显式指定的输入/输出文件有其各自的用户授权语义。应用检查不能抵抗同一账号并发改换目录或直接修改工作区。 |
| P1-01 | 一个有界 ZIP 解析同时用于验证和导入；固定成员集、必要哈希、严格 JSON、结构及数量校验共同决定拒绝。 | 保留有效 v1 包；拒绝超限、额外成员、结构有误的输入。哈希没有提供发布者身份鉴别。 |
| P1-02 / B-02 | light/full 导入都不授予 `VALIDATED`；保存原始状态和域级诊断记录、保留撤销墓碑。`retest-pack` 不重新执行包内测试。 | 从旧版本迁移的既有信任状态需单独复核；新导入单位不能直接晋升，应以本地新实践产生新证据。导入可能携带针对目标域的撤销；用户仍须核实来源。 |
| P1-03 / P1-04 / A-02 | 统一首次启动流程，允许 `--reconfigure`，使变更后的旧回执失效；移除环境变量进入自动安装计划的通路，并禁用旧 CLI 自动安装。 | 所有依赖由宿主所有者手工管理；“是”也不安装。旧回执会要求重新回答。工作区回执不是对用户身份的认证。 |
| P1-05 / A-05 | 示例从标准仓库布局定位代码，申请独占临时根，去除自动回答与递归删除；本地流程使用离线探测。 | 必须逐次亲自回答。生成的 trace/pack 位于脚本打印的新目录，历史跟踪文件不被覆盖。 |
| B-01 | 直接从 JSON 调用 `commit` 只接收 `CANDIDATE` 输入，并重置状态字段。 | 内部受信适配器提交仍使用自身的机械证据；这一限制不证明晋升阶段的证据来源均已认证。 |

独立验收、公开发行与后续发布阻塞项见 `SECURITY-AUDIT.md` 和 `REGRESSION-REPORT.md`。本分支不授权合并、公开仓库、重新生成正式发布包或声称通过专家认证。

## P0-02 续查加固

- 本地知识提交、状态修改、实践证据回写及包导入改用逐级不跟随链接的描述符操作。锁不再截断既有文件，追加检查已打开对象，替换使用独占暂存及同目录重命名。
- 受管 CLI 的运行记录、合约、备份、检查点、种子、报告和删除路径，以及部分适配器与首次启动写入，共用安全原语。受管目标遇到链接、非普通文件或不支持的宿主原语时拒绝。
- 这不是工作区沙箱或跨文件事务。外部工具输出、安装/探测布局、显式导出及开发工具仍有未迁移路径；完整清单及回归缺口见审计和回归报告。P0-02 不关闭。

## P0-02 b2 域事务与写入清单收敛

- `core/ioutil.py` 新增 `domain_txn`（`.lock` flock + 进程内重入守卫 + `recover_txn` 日志前滚）与 `atomic_write_many`（`.txn.json` 日志化多文件原子提交）；`safe_stage_dir`/`import_staged_file` 承载第三方工具输出；`write_explicit_*` 服务操作者显式输出；`safe_copy_file` 替换 copy2。
- `import_pack` 的知识/证据/manifest 三文件在域锁内日志化提交；本地 commit、反例/通过记录回写及 promote/quarantine/revoke/regress/publish/finalize 全部进入域事务，读在锁内重读、校验留在锁前（拒绝零工件）。
- 残余清单收敛：ingest 第三方输出入暂存只导入单链接普通文件产物；bootstrap/export_pack/freeze_corpus_snapshot/intent/doctor --out/grade_* json_out/check_score/开发资产脚本/check_isolation/run.sh heredoc 全部接入受管层；`$TRACE` 重定向、`mkdtemp`/`rmtree`、Doctor `TemporaryDirectory` 探测分类为独占临时目录保留。顺带修复 `bin/doctor.py` `main()` 中 `write_explicit_text` 的 NameError。
- 回归：`test_safe_writes` 15/15、`test_security_kpack` 66/66、新增 `test_safe_writes_b2` 37/37、`test_legacy_import_b2` 6/6；其余旧套件失败与修复前逐项相同（环境性，非证据）。P0-02 不关闭：修复侧验证非独立验收，远端干净克隆与安装验收未执行，远端 head 仍为 `df4845c`。

## P0-02 b3 线程绑定域事务与多文件写入日志化

- `core/ioutil.py`：`domain_txn` 重入归属绑定 `threading.get_ident()`（非持有线程经 `safe_lock` 阻塞，`atomic_write_many` 对非持有线程拒绝）；`_TXN_LEAF` 放宽允许 `:`（命名空间知识 id 用于 revoke 报告叶名，首字符仍字母数字）。
- `bin/autolearn.py`：`commit_knowledge`、`_link_passed_test_to_base`、`cmd_regress`（有变更时含报告）、`cmd_revoke`（事务内含 pending 报告，锁外 regress 子进程后改写为 complete）、`cmd_promote`（VALIDATED 写入）全部经 `atomic_write_many` 日志化提交；revision 统一经 `core.domain.next_revision`（manifest 与全部行 revision 最大值 +1），重复提交可调和旧版撕裂态。
- `cmd_promote`：`_promote_evaluate` 把 imported_from/zone/admission（含 rebuild-tests 重试、evidence_verdicts）/冲突判定收敛为同一函数，锁外仅前置筛选、锁内对重读内容全量重判，只按锁内判定行动。
- 加锁读者：`export_pack` 与 `cmd_apply` 在域目录存在时于 `domain_txn` 内读取（先前滚日志，一致快照）；`export_pack` 先校验 domain_id，缺失域不创建。其余读者保持无锁，只保证单文件 rename 原子。
- `cmd_finalize`：`_load_run`+`classify_stop` 移入 run 锁内。
- 回归：`test_txn_b3` 25/25；`test_safe_writes` 15/15、`test_security_kpack` 66/66、`test_safe_writes_b2` 37/37、`test_legacy_import_b2` 6/6、`test_rc1a_fix2`（runner）14/0；`305f2a0` 基线克隆上 `test_txn_b3` 22 失败 / 3 通过。P0-02 不关闭：修复侧验证非独立验收，远端验收未执行。

## P0-02 b4 锁内重复判定与日志前滚

- `core/ioutil.py`：`domain_txn` yield 本次获取是否前滚了 pending 日志（`recover_txn` 返回值；同线程嵌套 yield False）。
- `bin/autolearn.py`：`cmd_promote` 锁前筛选只短路 refuse——duplicate 落入 `domain_txn`，前滚后锁内重读重判，输出 `recovered_journal` 与锁内 manifest revision；`cmd_revoke` 删除锁外 REVOKED 提前返回，锁内重复分支只报告状态（`pending_reports`/`unreadable_reports`/`regress_status`），不跑 regress、不改写报告。锁前拒绝不变（rc 2、零写入、可按恢复前状态判定）；毒化/不可验证日志上的重复 promote 改为 `WorkspacePathError` fail-closed（B-16；重复 revoke 在基线已由锁前 `check_write_target` 拒绝）。
- B-15 run 级跨文件一致性处置为 BOUNDED 残余（b4 不改代码；R1–R8 不一致表与“每个 run 一个驱动、崩溃后查 R2/R5/R7”的用户指引见 `SECURITY-AUDIT.md`）；B-14 读者边界措辞确认（锁内/无锁读者清单、跨命名空间注记、取锁可创建 `.lock` 并前滚）。
- 回归：`test_txn_b4` 16/16（新）、`test_txn_b3` 25/25、`test_safe_writes` 15/15、`test_security_kpack` 66/66、`test_safe_writes_b2` 37/37、`test_legacy_import_b2` 6/6、`test_rc1a_fix2`（runner）14/0；`b7ab78b` 基线克隆上 `test_txn_b4` 4 错误 + 1 失败。P0-02 不关闭：修复侧验证非独立验收，远端验收未执行。

## P0-02 b5 revoke complete 语义、B-15 事务化与文档准确化

- `bin/autolearn.py`（B-17）：`cmd_revoke` 改为校验 `regress` 子进程 `returncode == 0` 与合法整数 summary（无 `error` 键）；失败或被 first-run 门禁拒绝时写 `status: "regress_failed"`、`regress_returncode` 与错误详情并返回非零 rc，不再伪报 `complete`/rc 0；`_revoke_report_state` 与重复 revoke 区分 `pending_reports`/`failed_reports`/`unreadable_reports` 与 `regress_status`（`pending` | `failed` | `none_pending`）。
- `bin/autolearn.py` + `core/decision.py`（B-15）：新增 `_save_run_txn`，将 `cmd_step`（前奏+主体+fatal）、`cmd_enqueue`、`cmd_cancel`、`cmd_expand`、`_apply_proposal`、`cmd_finalize`、`cmd_run_loop` 检查点更新及 `decision.append_decision` 全部纳入 `domain_txn(run_dir, base=BASE)` 与 `atomic_write_many` 联合日志，关闭 R2/R5/R6/R7，明确跨命名空间/外部副作用残余 R1/R3/R4/R8。
- `core/transfer.py`：`freeze_corpus_snapshot` 在 `safe_mkdir(dest_abs)` 前预检全部源根与单链接普通文件，使拒绝零工件。
- 文档准确化（7 项）：修正 `FINDINGS.json` B-15 run 锁描述、`LIMITATIONS.md` §16 恢复指引、`cmd_status` 分类（归入 B-15 无锁 run 读者）、补齐 B-14 4 处内置无锁域读者、收窄 R5 事件措辞、修正空域 `export_pack` 措辞与 `test_txn_b4.py` docstring、补明 `bin/doctor.py:308` 基目录创建动作。
- 回归：`test_txn_b5` 14/14（新，含部分 b2 全树拒绝快照）、`test_txn_b4` 16/16（补齐真实 first-run 前置，未改期望）、`test_txn_b3` 25/25、`test_safe_writes` 15/15、`test_security_kpack` 66/66、`test_safe_writes_b2` 37/37、`test_legacy_import_b2` 6/6、`test_rc1a_fix2`（真实 first-run runner）14/0。P0-02 不关闭：修复侧验证非独立验收，远端验收因无审批通道仍阻塞。

## P0-02 b6 V5-01/02/03 修复、b2 七类全树拒绝补齐与文档准确化

- `bin/autolearn.py`（V5-01）：`log_event` 纳入 `domain_txn(run_dir, base=BASE)`，消除锁外追加与 `_save_run_txn` 整文件替换 `events.jsonl` 的并发丢事件窗口。
- `bin/autolearn.py`（V5-02）：`_integrity_check` 全程持 `domain_txn(run_dir)` 锁内读改写保留 `used` 并经 `_save_run_txn` 联合提交恢复与事件；`cmd_create_run`、`cmd_eval`、`cmd_run_loop`（frozen 副本、`rounds.jsonl`+`loop_round`）纳入 `domain_txn(run_dir)` + `_save_run_txn` 联合日志；`cmd_decision_request` 与 `cmd_run_loop` 决策请求纳入 `domain_txn(run_dir)` 串行化（子目录顺序两次原子写，明确登记残余）；文档准确区分单文件锁内原子写与多文件联合日志写。
- `bin/autolearn.py`（V5-03）：`cmd_run_loop` 锁内 `_load_run` 后重新赋予全部 6 项初始化元数据（`contract_fingerprint`、`executor_version`、`model_label`、`host_mode`、`host_degraded`、`hostcap_probed_at`）并随 `_save_run_txn` 落盘。
- `bin/bootstrap.py`：`layout_workspace` 预检全部目标目录为非链接目录，拒绝零工件。
- `core/kpack.py`：`export_pack` docstring 补明首次取锁会创建 `.lock`。
- 文档准确化：更新 `FINDINGS.json`（`follow_up.open`、B-12 失败分支同步 B-17、B-15 精准范围与残余表）、`LIMITATIONS.md` §16（恢复入口条件前提与锁前提前返回、`regress_pending` 收窄为结果未记录、B-15 单文件/联合日志区分）及全部五份审计文档；保留 b5 既有 7 项已纠正表述不回退。
- 回归：`test_txn_b6` 17/17（新，含 V5-01/02/03 及 b2 全部 7 类逐类紧邻全树拒绝快照）、`test_txn_b5` 14/14、`test_txn_b4` 16/16、`test_txn_b3` 25/25、`test_safe_writes` 15/15、`test_security_kpack` 66/66、`test_safe_writes_b2` 37/37、`test_legacy_import_b2` 6/6、`test_rc1a_fix2`（真实 first-run runner）14/0。P0-02 不关闭：修复侧验证非独立验收，远端验收因无审批通道仍阻塞。

## P0-02 b7 V6-01/V6-02 修复、B-14/B-15 清单补齐与文档准确化

- `bin/autolearn.py`（V6-01）：`cmd_create_run` 在 `domain_txn(run_dir)` 内（待恢复 `.txn.json` 前滚之后）复核 `not args.force` 非存在条件，防止并发无 `--force` 创建覆盖先完成者的创建+enqueue 或崩溃后恢复的 run。
- `bin/autolearn.py`（V6-02）：`cmd_create_run` 在 `safe_mkdir` 前对全部 `_RUN_LEAVES` 与 `contracts/<cid>.json` 执行 `check_write_target(..., base=BASE)`，并将 `atomic_write(contract_path, c)` 移入 `domain_txn(run_dir)` 锁内非存在复核之后，使毒化 `.txn.json` 或毒化叶拒绝时整树（含 `contracts/`）零写入；同时明确登记 `contracts/<cid>.json` 与 `runs/<id>/` 跨目录非联合崩溃窗口。
- B-14 / B-15 清单补齐：B-14 内置无锁域读者补入 `core/intent.py::scan_domains` 与 `core/transfer.py::freeze_corpus_snapshot`（并说明语料抓取边界）；B-15 无锁 run 读者补入 `cmd_report`、`core/kpack._collect_passed_steps`、`_rebuild_tests_for_unit`、`cmd_run_loop` 锁外 `_load_run`、`cmd_eval`/`cmd_submit_proposal` 锁前读与 `core/transfer.freeze_corpus_snapshot`。
- 文档准确化（5 项）：`log_event` 从“单文件原子写”拆出为“锁内单文件追加（`O_APPEND`+`flock`+`fsync`，非原子 rename）”；`LIMITATIONS.md` §16 `publish` 无 `--approved` 限定为 `PUBLISHED`（`CANDIDATE` 会入锁）；修正 `REPRODUCTION-REPORT.md` b6 对 `decision_request`/`rounds` 的证据归属；显式区分 b5 历史断言与 b6/b7 现行边界；`FINDINGS.json` `follow_up.open` 补入 V6-01/V6-02 与独立证实的请求+事件两次写崩溃残余。
- 回归：`test_txn_b7` 4/4（新）、`test_txn_b6` 17/17、`test_txn_b5` 14/14、`test_txn_b4` 16/16、`test_txn_b3` 25/25、`test_safe_writes` 15/15、`test_security_kpack` 66/66、`test_safe_writes_b2` 37/37、`test_legacy_import_b2` 6/6、`test_rc1a_fix2`（真实 first-run runner）14/0。P0-02 不关闭：修复侧验证非独立验收，远端验收因无审批通道仍阻塞。

## P0-02 b8 V7-01/V7-02 修复、读者边界细化与残余收口

- `core/ioutil.py` + `bin/autolearn.py`（V7-01）：新增只读预检 `check_txn_journal(dir, *, base=None)`，在 `cmd_create_run` 调用 `safe_mkdir` 前与 `domain_txn` 调用 `safe_lock` 前预检 `.txn.json`（保留锁内 `recover_txn`），使静态损坏/硬链接/符号链接 `.txn.json` 在 `.lock` 缺失状态下也于建锁前 fail-closed（全树零变化、`.lock` 不创建）；并精确限定并发预检后毒化前提，移除无前提绝对整树零写入措辞。
- `bin/autolearn.py`（V7-02）：`cmd_decision_request` 锁前 `_load_run(args.run)` 改为 `_run_dir(args.run)`，仅在 `domain_txn` 前滚 `.txn.json` 后读取 run 状态，解决合法 `.txn.json` 存在而 `ledger.json` 缺失时在恢复前抛 `FileNotFoundError` 的阻断问题。
- 文档准确化与残余收口：B-14 单列历史兼容读取 `core/kpack.py:318–335::imported_passed_attestations`（经 `imported_passed_steps`/`imported_test_ok` 读旧 `imported_passed_steps.json`）；B-15 移出已修复的 `cmd_decision_request` 锁前读并保留其余 8 类无锁 run 读者、R1/R3/R4/R8、请求+事件两次写窗口及 `cmd_create_run` 跨目录崩溃窗口（明确不得将 V6-02/V7-01 毒化拒绝外推至跨目录窗口）；保留 b7 五项文档修正不回退。
- 回归：`test_txn_b8` 5/5（新）、`test_txn_b7` 4/4、`test_txn_b6` 17/17、`test_txn_b5` 14/14、`test_txn_b4` 16/16、`test_txn_b3` 25/25、`test_safe_writes` 15/15、`test_security_kpack` 66/66、`test_safe_writes_b2` 37/37、`test_legacy_import_b2` 6/6、`test_rc1a_fix2`（真实 first-run runner）14/0。P0-02 不关闭：修复侧验证非独立验收，远端验收因无审批通道仍阻塞。
