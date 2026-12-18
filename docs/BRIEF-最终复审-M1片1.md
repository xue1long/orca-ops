# 独立复审任务书（最终轮）：M1 垂直切片 1 @ `fc4fbb5`

**被审提交**：`fc4fbb5`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix3`）
**祖先链**：`514116a`（F15 脆测试修复）→ `fb2c7bd`（F1–F14）→ `49c7322`（初版切片）
**基线规范**：`docs/baseline/`（正文 + 附件 A–D）
**历次修复清单**：`docs/FIX-M1片1-第1轮.md`（F1–F14）、`docs/FIX-M1片1-第2轮.md`（F15）、`docs/FIX-M1片1-第3轮.md`（G1–G6）

> 这是 M1 片 1 的**收口复审**。秘书办已定的收口标准：
> **① 复审无「必须修正」项　② pytest 全绿　③ 秘书办自己的反例通过** → 片 1 收口，进入片 2。
> 所以请把力气花在「找出会挡住收口的问题」上，不要为风格提意见。

---

## 0. 取用方式

```bash
git -C "D:/5-Project/orca-ops" worktree add --detach "$TEMP/orca-ops-final-review" fc4fbb5
cd "$TEMP/orca-ops-final-review"
uv sync
```

**不要**动主仓库、不要动别人的工作区；**不要** `git commit/push/merge/切分支`；
**不要**读 Orca 内部数据库；**不访问外部网络**；**不要整包 dump 任何 `--json`**。

## 1. 报告必须写进文件（硬要求）

Orca 对 worker 的 transcript 与 `lastAssistantMessage` 都有长度截断（实测 200 字符与数 KB 处被
`… (truncated)` 截掉）。**上一轮复审的四段报告就是这样丢了 B/C/D 三段。**

请把**完整报告**写到 `$TEMP/orca-ops-final-review/docs/reviews/final-review.md`
（在你的临时工作区里写，**不要提交**），最终消息里只放：
四段摘要（A 必须修正 / B 应当补充 / C 无异议项确认 / D 遗留 UNKNOWN）+ 该文件路径 + pytest 真实输出。
每条结论标 `CONFIRMED`（你实际取证）/ `UNVERIFIED` / `UNKNOWN`。

## 2. 秘书办已独立复验通过的项（**直接采信为前提，不要重复跑**）

- 干净副本上 `uv run pytest` → **32 passed**
- **F12**：`--window "2026-12-19 Asia/Shanghai"` → n=1 d=2；窗口外的窗口 → n=None d=0 N/A
- **F13（基础形态）**：`collection_complete=False` → 全部 `unknown`；`True` → 全部 `missed`
- **F1**：`--window "机密正文-ABC123"` → `invalid window identifier`，exit 2，未创建 data/
- **F2/F3**：非法 start/end → `timestamp is not a valid ISO time`，exit 2，不回显原值、不留文件
- **F6**：A01 定义含基线 §6 全套记录项
- **F9**：`usage` 内可关联标识已哈希
- **F15**：脆测试已改成行为断言 + 语言无关判定
- **git 完整性**：`49c7322` 未被改写；`docs/baseline/` 未改动，附件 blob 哈希仍 `cfe795f9c5b49991`；
  `git diff --check` 干净；工作区干净

## 3. 你要查的

### R1. G1–G6 的**实现真实性**（逐项，不要抽样）

| | 必须独立验证的命题 |
|---|---|
| **G1** | 完整性判定确实**按 slot**：取该 slot 在 grace 界之后的观测来判；**旧完整采集不能覆盖更新的截断**；不存在对应观测的 slot 判 `unknown` 而非 `missed`；报告能看出每个 slot 的判定依据 |
| **G2** | 解析失败的观测**不再静默丢弃**：被计数、automation ID 被保留、受影响 slot 判 `unknown`、失败计数在 reconcile / doctor / report **三处都可见** |
| **G3** | 未知 trigger **只落哈希**：台账里既无原值、**也无字符过滤后的近似值** |
| **G4** | 配置类错误的异常与 stderr 里**不含** rrule 等自由文本、**不含完整绝对路径** |
| **G5** | 缺 `id` 的重复记录只落一条 |
| **G6** | 完整性以**数据库列**为准：构造「列里有 truncated、payload 里没有」的记录，判定仍正确 |

G1 是本轮最关键的一项：它把"采集不完整"从一个 automation 级开关变成 slot 级判定，
请重点构造**混合场景**：同一 automation 的一次旧完整采集 + 一次新截断采集，
断言不同 slot 落在不同结论上（而不是全部 unknown 或全部 missed）。

### R2. 回归（贴真实输出）

F1–F15 是否仍然成立？特别是：
- 逐对象字段白名单仍生效（正文哨兵不落盘）
- `unknown` 不折成 0；分母 0 → `N/A`（不显示 0 或 100%）
- `doctor` 不改台账（用你自己的方法验）
- manual 运行不进 scheduled A01 分子分母，且报告可见
- 报告首行仍是 `ops_run_freshness`
- 幂等：同一批采集跑两次不重复计数
- `docs/baseline/` 未改动

### R3. 主动找上一轮那四类错误的**同类**

1. **自由文本入参/配置/外部值无约束就落库或进报告**
2. **失败路径先产生副作用再校验**（失败却留下文件或写入）
3. **静默兜底**（`default=True`、`.get(...) or []`、异常被吞）把"没采到"当"没发生"
4. **只有文档散文保证、代码与文档不一致** —— 抽查 ADR 0004 / 0005 与 `docs/m1-slice1.md` 的每条声称，逐条回代码核对

### R4. 测试质量

- 对 **G1–G6 的六个新测试**做变异检验：临时把被测行为改坏，确认对应测试会红，然后**还原**
  （收尾贴 `git status --short` 证明工作区无改动）。
- 有没有测试仍在断言散文措辞（脆断言）？

## 4. 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。
但**完整报告必须同时写进文件**（见第 1 节）。

发现问题只报现象与证据，**不要改代码**（修复由实现者做）。
若你认为片 1 可以收口，请明确说「无阻止收口的问题」，并列出你会带进片 2 的待办。
