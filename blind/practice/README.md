# 盲测实践任务（R4）

A/B/C 三组收到完全相同的任务输入（任务由实验组分发）。本目录只含任务设计、
答案 key 与客观检查器。

## 文件

| 文件 | 说明 |
|---|---|
| task1.md / task1_melody.musicxml | 任务 1：同一 D 大调旋律的进行曲 / 摇篮曲两种配器 |
| task1_correct_march.musicxml / task1_correct_lullaby.musicxml | 任务 1 参考正确稿（检查器验证用，应全过） |
| task2.md / task2_melody.musicxml | 任务 2：G 小调慢速旋律，弦乐四声部依次进入的复调织体 |
| task2_correct_poly.musicxml | 任务 2 参考正确稿 |
| task3.md / task3_faulty_score.musicxml | 任务 3：含 6 处错误的摇篮曲总谱（错误清单见 task3_errors.json） |
| task3_correct_repair.musicxml | 任务 3 修复参考稿（应全过） |
| task3_errors.json | 任务 3 答案 key：6 处错误的种类与位置 |
| task4.md / task4_melody.musicxml | 任务 4：6/8 A 小调舞曲，模板 A/B 均不适用，须设计替代方案 |
| task4_correct_alternative.musicxml | 任务 4 参考正确稿 |
| tasks.json | 各任务的机器可读约束（拍号、小节、必备/禁用乐器、速度范围、期望实际音高、依次进入顺序） |
| check_score.py | 客观检查器（标准库 only） |
| build_practice_files.py | 生成全部 .musicxml / tasks.json / task3_errors.json 的脚本（可复现） |
| validation-*.json | 检查器验证运行的真实输出（正确稿全过、错误稿逐项报错） |

## 检查器用法

```bash
python3 check_score.py --score <提交.musicxml> --task task1 --variant march
python3 check_score.py --score <提交.musicxml> --task task3
python3 check_score.py --compare <进行曲.musicxml> <摇篮曲.musicxml> --task task1
```

退出码 0 = 全部硬检查通过，1 = 有硬检查失败。

## 隔离说明

隔离是指令级而非技术沙箱：作答的子智能体须被指令要求不得读取
`blind/`（题库、答案 key、标准表、任务答案）与 `holdout/` 的答案 key；
文件系统不强制隔离。实验组分发任务时只给 task*.md 与旋律 .musicxml，
不得给 tasks.json、task3_errors.json、check_score.py 或任何 *_correct_*.musicxml。

## 听觉边界（硬规则）

本机无试听、无谱面 OCR、无 ASR。检查器与任务说明都**不得**输出“听觉已验证”
类结论。审美只给结构代理清单（声部间距、加倍、声部平衡），并明确标注为
结构代理、不是听觉结论。任务 4 的方案思路文字须由人工或独立模型另行评分，
不由检查器打分。
