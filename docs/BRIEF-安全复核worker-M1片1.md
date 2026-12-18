# 独立安全复核任务书（执行版）：M1 垂直切片 1

> 这不是第二份复核任务书，是**安全专项**的执行版。上限 30 项 QA 核查由另一个 worker 负责；
> 你只做安全面，且**必须真跑命令**——上一位安全复核员只做了静态阅读，运行时行为全留成 UNKNOWN。

---

## 0. 被审对象与取用方式

- 被审提交：**`49c7322`**（分支 `orca-ops-dev/m1-automation-a01-readonly`），仓库 `D:\5-Project\orca-ops`
- 在 `%TEMP%` 下另建**只读**工作区（不要动主仓库、不要动别人的工作区）：

```bash
git -C "D:/5-Project/orca-ops" worktree add --detach "$TEMP/orca-ops-sec-review" 49c7322
cd "$TEMP/orca-ops-sec-review"
uv sync
```

- **不要** `git commit` / `push` / `merge` / 切分支改东西；**不要**读 Orca 内部数据库
  （`orchestration.db`、`bot-items.sqlite`、`ai-vault/*.sqlite`）；**不访问外部网络**。
- **不要整包 dump 任何 `--json`**（这正是你要验的纪律）。

## 1. 秘书办已独立验过并成立的项（**不要重复**，直接采信为前提）

- `uv run pytest` → 13 passed
- `doctor` 运行前后**整个 data/ 目录**内容哈希不变（目录级 find+sort+sha256sum 比对）
- 台账 SQLite 三表全量扫描 + 报告全文扫描：`PILOT-OK` / run 的 `title` / `precheckResult.stdout|stderr`
  三个哨兵**零命中**
- `data/` 与 `*.sqlite` 被 `.gitignore` 覆盖（`.gitignore:11:data/`），`git status` 干净
- 真实采集与对账：collect 6 条观测、reconcile 29 条 occurrence、A01 n=0 d=1 status=n/d
- 报告首行是 `ops_run_freshness | DQ01 100% (1/1) | ... | fresh`
- `Plan-external runs` 段正确把 manual 那条标为 `kind=manual ... excluded from scheduled A01`
- 适配器逐对象白名单（`project_automation` / `project_run`，`runContext`/`startedBy`/`outputSnapshot`/
  `precheckResult`/`error`/`usage` 各自投影）；`outputSnapshot` 白名单只有 `format`/`capturedAt`/`truncated`，
  `precheckResult` 只有 `exitCode`/`timedOut`/`durationMs`
- `evaluator.py` 把 unknown 纳入相关集合，有 unknown 时状态为 `unknown`、分子为 `None`（不折成 0）
- CLI 通过 subprocess 调 Orca，只允许 `automations list/show/runs` 三个子命令
- 静态检查未见凭据、消息正文或单次运行取值被固化成指标规则

## 2. 你要独立判定的新问题（秘书办已定位，但需要你独立取证）

### N1（高优先）`--window` 是自由文本注入路径

`cli.py` 里 `sub.choices["evaluate"].add_argument("--window", default="configured UTC interval")`
**没有任何校验**，该值经 `evaluate(..., window=window)` 落进 `metric_results.window`，
并被 `report.py` 第 18 行直接渲染进报告。

**要判定的**：任意调用者能否把**正文级自由文本**通过 `--window`（或 `--start`/`--end`）
写进台账并渲染到报告里？请**实际构造一次**（例如 `--window "机密正文-ABC123"`），
贴出：台账里该值的落点、报告里的渲染结果、以及你对"这是否违反基线 §3.3 只存引用/不存正文"的判定。
同时检查 `--start` / `--end` 是否同类问题（它们被送进 reconciler 的槽位生成，解析失败时异常文本是否回显原值）。

### N2（中优先）`providerSessionId` / `attribution` 的处理与自述不符

`docs/m1-slice1.md` 声称"`providerSessionId` 与 `attribution` 只存 SHA-256 引用"。
但 `orca_cli.py` 第 25–29 行的 `FIELDS_USAGE` **不含**这两个字段（会被丢弃），
第 74–77 行的哈希只作用于 **run 顶层**的同名键——而真实 Orca run 记录里这两个键**只存在于 `usage` 内**
（run 顶层没有），所以哈希路径对真实数据**从未触发**。

**要判定的**：这是"实现比自述更严格"（可接受但文档失真）、还是"实现与自述相反"（更严重）？
请以真实 run 记录为准核实顶层到底有没有这两个键，并给出你对**文档表述**与**死代码处理**的判定。

### N3（中优先）未知 trigger 的自由文本回显

`orca_cli.py` 第 89 行 `raise ValueError(f"unrecognized automation trigger: {trigger}")`，
`cli.py` 第 176–177 行把异常文本打到 stderr。`trigger` 来自 Orca 记录，属外部来源自由文本。
**要判定的**：这构成需要限制的回显路径吗？请给出判定与建议的**最小**约束（长度/字符集/是否落盘）。

### N4（高优先）报告是泄漏面更大的通道

**要判定的**：`report.py` 渲染了哪些来自外部的自由文本字段（`metric.window`、`evidence_refs`、
`automation_id`、`evidence_ref`、freshness 段）。逐个判断：这些值是否可能承载正文？
其中 `automation_id` 与 `evidence_ref` 形如 `orca-run:<uuid>`，请确认实现里**不会**把 run 的 title
或 content 拼进 `evidence_ref`。另外 `--json` 报告同时返回 `markdown` 与 `model` 两个结构，
请确认 `model` 里没有比 markdown 更多的字段被带出。

### N5 写入副作用的运行时验证（静态看得到的，都给我跑出来）

- `doctor`：运行前后整个工作区（排除 `.git`/`.venv`/`.git` 内部）的**文件清单 + mtime + sha256** 快照比对
- `collect`：运行前后比对，确认**只有** `data/ledger.sqlite` 变化，没有临时文件残留
- `report`：确认只读打开（`mode=ro`），运行前后台账哈希不变
- 异常路径：故意传一个非法 `--metric`、一个非法 `--start`、一个非法 TOML（在**你那个临时工作区**里改副本，
  不要改仓库），确认：报错清晰、**退出码非 0**、且**异常文本里不含路径以外的敏感内容**、且**没有写入任何文件**

### N6 与基线不变量的一致性（跑出来，不是读出来）

- 全仓 grep 确认**没有**实现：自动修复、派发开关、`OrcaWriteGateway`、Issue/Repair/ApprovalRef 状态机、
  任何写回 Orca 的路径
- 确认采集路径**只读** Orca 侧数据

## 3. 回传方式（硬要求）

**回传方式（硬要求）**

你是 **supervised worker**：你的**最终消息本身就是报告**，Orca 会自动把它作为 worker report 送达研发秘书办。
**不要**使用 `orca orchestration reply` —— 那是 Bot 角色（安全部/架构部）的机制，
supervised worker 的 inbox 里没有那条消息，worker 也没有对应的消息 id，用了会卡住等一个永远不来的 id。
直接把你结论写进最终消息即可。

输出四段：**A. 必须修正** / **B. 应当补充** / **C. 无异议项确认** / **D. 遗留 UNKNOWN**，
每条标 `CONFIRMED`（你实际取证）/ `UNVERIFIED` / `UNKNOWN`。

不要改代码（修复由实现者做），不要给重构建议，不要重新设计接口。发现问题只报现象与证据。
