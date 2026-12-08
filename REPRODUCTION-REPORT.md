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
