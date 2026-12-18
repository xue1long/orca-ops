# 收口复审任务书（第 3 次 · 末轮）：M1 垂直切片 1 @ `abd0a13`

**被审提交**：`abd0a13`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix6`，已并入 main 的全部任务书与决策记录历史）
**祖先链**：`b898770` → `e7d78ac` → `fc4fbb5` → `514116a` → `fb2c7bd` → `49c7322`
**基线规范**：`docs/baseline/`（正文 + 附件 A–D）
**历次清单**：`docs/FIX-M1片1-第1..6轮.md`（F1–F14 / F15 / G1–G6 / H1–H5 / I1–I4 / J1–J4）—— **本分支已自带全部清单与 ADR 0004–0008**

> 秘书办的收口标准：**① 复审无「必须修正」项　② pytest 全绿　③ 秘书办反例通过**。
> ②③ 已满足（见第 2 节）。**若本轮只剩「应当补充」，片 1 即收口**，请明说并列出带进片 2 的待办。

---

## 0. 取用方式

```bash
git -C "D:/5-Project/orca-ops" worktree add --detach "$TEMP/orca-ops-close3" abd0a13
cd "$TEMP/orca-ops-close3"
uv sync
```

**不要**动主仓库或别人的工作区；**不要** `git commit/push/merge/切分支`；
**不要**读 Orca 内部数据库；**不访问外部网络**；**不要整包 dump 任何 `--json`**。

## 1. 报告必须写进文件（硬要求）

**完整报告写到 `$TEMP/orca-ops-close3/docs/reviews/close3.md`**（不要提交），
最终消息只放四段摘要 + 该路径 + pytest 真实输出。每条结论标 `CONFIRMED` / `UNVERIFIED` / `UNKNOWN`。

## 2. 秘书办已独立复验通过的项（**直接采信为前提，不要重复跑**）

- 干净副本 `uv run pytest` → **98 passed**
- **J1（守卫自证）**：把 `grace_minutes` 的错误消息改成回显值后，
  `test_h2_every_plan_field_is_validated_before_ledger` 的 **4 个参数化用例变红**
  （修复前同一变异是 17 passed 全绿）。`readouterr().out + readouterr().err` 写法已清零；
  剩余的多处 `readouterr()` 均为「每次读取前有一次命令执行」的正确用法。
- **J2**：列表层采集失败 → `collect` 退出码 2，落 `collection_failures: 2` 与两个 automation ID，
  **doctor 与 report 的 collection 段都能看到**，report 同时标 `truncated: true` / `complete: false`
- **J3**：`metrics.toml` 的 `owner` 注入 3000 字符 → `orca-ops: metrics.toml: owner must be printable text of 1 to 2048 characters`，
  无回显、无台账；注入控制字符 → `orca-ops: cannot load TOML metrics.toml`，无台账
  （注意：`load_metrics` 只在 `doctor` 与 `evaluate` 路径加载，`reconcile` 不加载 metrics.toml）
- **J4**：ADR 0008 已写；`test_j2_j4_list_failure_is_recorded_and_old_evidence_remains_valid` 覆盖该链路
- **回归**：五个哨兵泄漏扫描 **0 命中**、`doctor` 不改台账、报告首行 `ops_run_freshness`、
  F12 窗口隔离（`n=2 d=3` vs `n=None d=0 N/A`）
- **git 完整性**：`49c7322` 未被改写；`docs/baseline/` 未改动，附件 blob 哈希仍 `cfe795f9c5b49991`；
  `git diff --check` 干净

## 3. 本轮要查的

### R1. J1–J4 的实现真实性

| | 必须独立验证 |
|---|---|
| **J1** | 配置字段守卫**真的**检查 stderr；`test_h2_stderr_echo_guard_rejects_a_mutated_echoing_error` 这条自证**真的能失败**（请做一次变异验证它会红）；全仓库没有残留的 `readouterr()` 连读写法 |
| **J2** | 列表层失败与 run 层失败走**同一套**机制；失败后相关槽位是 `unknown` 而非 `missed`；**配置错误零副作用**这条没被破坏（配置错误 → 不建台账；采集失败 → 有可见记录） |
| **J3** | `metrics.toml` 每个自由文本字段（formula/version/definition/evidence_index/inclusion_rule/window/timezone/missing_rule/threshold/owner）与列表字段（source_fields）都被约束；错误不回显原值 |
| **J4** | 列表层失败后接续 reconcile 的行为与 ADR 0008 一致，且被测试钉住 |

### R2. 回归（贴真实输出）

F1–F15、G1–G6、H1–H5、I1–I4、J1–J4 是否仍成立？特别是：逐对象字段白名单、`unknown` 不折 0、
分母 0 → `N/A`、manual 不进 scheduled A01、报告首行、幂等、基线未改动。

### R3. **本轮新增的硬规矩：每一道守卫都必须有变异自证**

秘书办已把这条定为片 2 的验收标准，请在本轮一并检查**片 1 现存的所有守卫**：

- 找出所有"防回归"的测试（配置校验、响应形状守卫、正文投影、幂等、窗口筛选、完整性与完整性规则），
  逐个做**变异检验**：临时改坏被测行为，确认对应测试会红，然后**还原**。
- 报告里给出一张表：守卫名称 / 变异方式 / 是否如期变红 / 是否已还原。
- 指出**任何"恒绿但抓不到东西"的守卫**（例如断言了空串、断言了不相关的量、
  或者只断言了"没有报错"却没断言"该报的报了"）。这是片 1 反复咬人的那一类，务必查透。

### R4. 主动找那四类错误的**同类**

1. 自由文本入参/配置/外部值无约束就落库或进报告
2. 失败路径先产生副作用再校验（失败却留下文件或写入）
3. 静默兜底（`default=True`、`.get(...) or []`、异常被吞）把「没采到」当「没发生」
4. 只有文档散文保证、代码与文档不一致 —— 抽查 ADR 0004/0005/0006/0007/0008 与 `docs/m1-slice1.md`
   的每条声称，逐条回代码核对

## 4. 结论要求（决定片 1 收不收口）

明确给出二选一：

- **「无阻止收口的问题」** —— 并列出你会带进片 2 的待办（越具体越好、直接可执行）；
- **「存在阻止收口的问题」** —— 逐条给出「现象 → 实际 → 证据」，每条须是你**亲自取证**的。

不要为风格、命名、注释提意见；只报**会阻止收口**的问题与**必须带进片 2**的待办。
若你认为片 1 可以带风险收口，请明说"可收口，风险为 X"。
