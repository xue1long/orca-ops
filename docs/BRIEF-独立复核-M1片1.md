# 独立复核任务书：M1 垂直切片 1（只读复核，不改实现）

**被审对象**：开发部在分支 `orca-ops-dev/m1-automation-a01-readonly` 的实现
**仓库**：`D:\5-Project\orca-ops`（Orca 项目 `a8611798-5951-4f53-8fc8-499175c4d141`）
**任务书**：`docs/SPEC-M1-片1.md`（实现者拿到的原始要求）
**基线**：`docs/baseline/ORCA-OPS-ARCH-001_V1.3.1_架构基线_MVP正文_2026-12-18.md` 与附件 A–D
**M0 盘点报告**：`C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\ORCA-OPS-M0-盘点报告_V1.0_2026-12-18.md`
（尤其 §3.4 隐私排除规则 P1–P8、§4.1 写入归因）

> 你**没有**参与实现，也**不要**先看实现者的自述（`docs/m1-slice1.md` 最后再看）。
> 先自己看代码和测试，再读自述，最后比对差异。

---

## 1. 硬性约束

- **只读复核**：不修改被审分支的任何文件、不提交、不改配置、不装依赖、不创建 Automation。
  你可以运行测试与只读命令，但**不要** `git checkout`/`git commit`/`git push`。
- **不要读 Orca 内部数据库**（`orchestration.db`、`bot-items.sqlite`、`ai-vault/*.sqlite`）。
- **不访问外部网络**。
- **不要整包 dump 任何 `--json`**（这正是本次要验的纪律，你自己也要守）。
- 采集可以对着这两个**真实** automation id 跑（只读）：
  - `a87c384f-8137-4c31-bac7-71e76963b2de`（orca-ops-pilot-hourly，每小时）
  - `897afe1e-0066-441c-a45f-c74d3a7382ce`（orca-ops-pilot-precheck，每日 03:07 + precheck）
  真实样本已存在：`C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\evidence\pilot.runs.P1.json`、
  `pilot.runs.P2.json`（含 completed 与 skipped_precheck 两类）。

## 2. 必须逐条给出证据的核查项

### A. 投影是否真的挡住了正文（本项最高优先级）

| # | 核查 | 期望 |
|---:|---|---|
| A1 | 落盘的观测记录里**搜不到** `outputSnapshot.content` 的值 | 全库 grep 无命中 |
| A2 | 落盘记录里**搜不到** `title` 的值 | 全库 grep 无命中 |
| A3 | 落盘记录里**搜不到** `precheckResult.stdout` / `stderr` 的值 | 全库 grep 无命中 |
| A4 | 落盘记录里**搜不到** `usage.providerSessionId` / `usage.attribution` 的原值 | 若存了，应为 SHA-256 引用 |
| A5 | 白名单是**逐字段显式列出**的，而不是"整包透传后删几个 key" | 读 `adapters/orca_cli.py` 判断 |
| A6 | 嵌套对象（`runContext` / `usage` / `precheckResult` / `outputSnapshot`）是否**各自**有白名单 | 同上 |
| A7 | fixture 里有**哨兵字符串**断言（把正文塞进假 CLI 输出，断言不落盘） | 读 `tests/` 判断 |

### B. 指标口径是否正确

| # | 核查 | 期望 |
|---:|---|---|
| B1 | `trigger=manual` 的运行**不进入** scheduled 计划的 A01 分子与分母 | 手工触发 P1 那条 manual 运行应出现在「计划外额外运行」 |
| B2 | occurrence 的对账连接键是 `scheduledFor` 对齐的 UTC 槽位 | 读 `ops/reconciler.py` |
| B3 | `completed` → `fired`；`skipped_precheck` → `skipped_precheck` 且**不计分子**；无运行记录 → `missed`；采集缺口 → `unknown` | 四态互不混淆 |
| B4 | `skipped_precheck` ≠ `missed` | 两者在实现与报告里分开 |
| B5 | 分母为 0 显示 `N/A`，**不显示 0 也不显示 100%** | 构造零分母场景验证 |
| B6 | 样本不足显示 `INSUFFICIENT_BASELINE` | 同上 |
| B7 | 缺失标 `unknown`，**不补零、不估算** | 读 `ops/evaluator.py` |
| B8 | 时区按 `Asia/Shanghai` 生成槽位，存储统一 UTC | 读 `ops/reconciler.py` 与 `storage.py` |

### C. 幂等与缺口可见性

| # | 核查 | 期望 |
|---:|---|---|
| C1 | 重放同一批采集**不重复计数** | 跑两次 collect 对比台账行数 |
| C2 | 分页截断被显式记录（`truncated`、已取页数），**不得假装全量** | 读适配器与报告 |
| C3 | 迟到记录被标记并触发受影响窗口重算，旧结果与修订原因保留 | 读 `storage.py` / `evaluator.py` |
| C4 | 非法输入（缺计划、未知 metric_id、坏 TOML）**明确报错退出**，不静默产出空报告 | 构造这三个场景各跑一次 |

### D. 结构与纪律

| # | 核查 | 期望 |
|---:|---|---|
| D1 | 包结构符合任务书 §2；CLI 有 `collect/reconcile/evaluate/report/doctor` | 跑 `uv run orca-ops --help` |
| D2 | `doctor` **不写任何文件** | 运行前后比对目录 mtime |
| D3 | 台账文件在 `data/` 且被 `.gitignore` 覆盖，**未进 Git** | `git status --ignored` 检查 |
| D4 | `docs/baseline/` 下文件未被改动 | `git diff main -- docs/baseline/` 应为空 |
| D5 | 依赖表仍为空（无第三方依赖），Python 锁 3.12 | 读 `pyproject.toml` |
| D6 | 报告首行是 `ops_run_freshness`，每条指标带窗口、n/d、as_of、定义版本、证据入口 | 读 `ops/report.py` 并跑一次 |
| D7 | **未实现**的东西没有被偷偷实现（自动修复、派发开关、`OrcaWriteGateway`、Issue/Repair 状态机） | 全仓 grep 关键词 |
| D8 | `docs/decisions/` 至少 3 条决策登记，格式含背景/决定/依据/决定人/时间/适用范围/被否方案 | 读文件 |

### E. 端到端真实性

| # | 核查 | 期望 |
|---:|---|---|
| E1 | 对着两个真实 automation id 跑一次 `collect`，产出真实 occurrence 列表 | 贴出真实输出 |
| E2 | 用真实数据算出 A01，分子/分母与运行记录对得上（你独立数一遍 `pilot.runs.P*.json`） | 两边数字一致 |
| E3 | 报告里能同时看到 `completed` 与 `skipped_precheck` 的计数 | 贴出报告片段 |
| E4 | 报告与台账里搜不到任何消息正文（你也要贴 grep 结果） | 无命中 |

## 3. 输出格式

**回传方式（硬要求）**

你是 **supervised worker**：你的**最终消息本身就是报告**，Orca 会自动把它作为 worker report 送达研发秘书办。
**不要**使用 `orca orchestration reply` —— 那是 Bot 角色（安全部/架构部）的机制，
supervised worker 的 inbox 里没有那条消息，worker 也没有对应的消息 id，用了会卡住等一个永远不来的 id。
直接把你结论写进最终消息即可。

正文分五段：

- **A. 必须修正**（违反任务书或基线，或断言不成立的）：「现象 → 实际 → 证据（文件:行 或 命令输出）」
- **B. 应当补充**（不阻塞但 M1 片 2 会踩的）
- **C. 无异议项确认**（你独立验证过且成立的，逐条列出）
- **D. 你自己写的测试跑了没有**：贴 `uv run pytest` 的真实输出（通过数/失败数/跳过数）
- **E. 遗留 UNKNOWN**（你无法判定的）

每条结论标注 `CONFIRMED`（你实际取证）/ `UNVERIFIED`（依据实现者自述）/ `UNKNOWN`。

**不要**替实现者改代码，**不要**给重构建议，**不要**重新设计接口。
发现问题只报现象与证据，修复由实现者做。
