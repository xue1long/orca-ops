# 任务书：M1 垂直切片 1 —— 从 Orca Automation 采集到 A01 与只读报告

**项目名称**：Orca Bot 运行质量与持续改进体系（Orca BotOps）
**项目**：orca-ops（`D:\5-Project\orca-ops`，基线 ORCA-OPS-ARCH-001 V1.3.1）
**执行体**：开发部　**上游**：研发秘书办（基线与 M0 盘点已定稿）
**基线**：`docs/baseline/ORCA-OPS-ARCH-001_V1.3.1_架构基线_MVP正文_2026-12-18.md` 与附件 A–D（**开工前必读**）
**M0 盘点报告**：`C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\ORCA-OPS-M0-盘点报告_V1.0_2026-12-18.md`（尤其 §3.1 能力矩阵、§3.4 隐私规则、§4.1 写入归因）

---

## 0. 你要交付的一句话

**一条端到端能跑通的窄管道**：`orca automations list --json` → 字段级投影 → 观测事实落 SQLite →
按版本化计划生成 Expected Occurrence → 算出 A01 → 产出一份只读 Markdown 报告（顶部有 `ops_run_freshness` 固定行）。

**不要**一次建全量模型。40 必填字段、35 条迁移、附件 A 的扩展指标，本片一律不碰。

---

## 1. 硬约束（违反即退回）

1. **只读优先**：本片只采集、只读计算、只写自己的台账。**不实现** `OrcaWriteGateway`、不提供自动派发开关、
   不做任何自动修复（基线正文 §1.2 第 4 条、§1.3 L2）。
2. **单写入入口**：台账只能由 `orca-ops` CLI 写入；台账文件不进 Git（`.gitignore` 已含 `data/`、`*.sqlite`）。
3. **metadata-only 采集**：**禁止整包 dump `--json` 落盘**。所有 CLI 输出必须先经**显式字段白名单投影**。
   这是 M0 的实测教训：`orca agent list --json` 的 55 条里有 **43 条含 `lastAssistantMessage` 正文全文**。
   投影后落盘的记录里**不得出现**消息正文、任务标题正文、文件正文、凭据。
   规则见 M0 报告 §3.4 的 P1–P8，本片至少落实 P1、P2、P5、P6。
4. **未知 ≠ 失败 ≠ 零**：分母为 0 显示 `N/A`（不显示 100%、不显示 0）；样本不足显示 `INSUFFICIENT_BASELINE`；
   缺失标 `unknown`；**不补零、不估算**（基线正文 §6 规则段）。
5. **幂等**：以来源稳定 ID 或可重放键做幂等；重放、重启、重复分页**不重复计数**（基线 §3.3 第 1 条）。
6. **UTC 存储**，保留业务时区与计划版本；区分 `scheduled_at / due_at / occurred_at / started_at / completed_at / observed_at`（§3.3 第 2 条）。
7. **不读 Orca 内部数据库**（`orchestration.db`、`bot-items.sqlite`、`ai-vault/*.sqlite` 等一律不碰）；
   **不写** Orca 内部数据目录（基线 §2.3）。
8. **无第三方依赖**：`pyproject.toml` 的 `dependencies` 保持为空。配置用 stdlib `tomllib` 读 TOML。
9. **Python 3.12**（`.python-version` 已锁；uv 托管的 3.12.13 已在 `C:\Users\HP\AppData\Roaming\uv\python\`）。
   用 `uv run pytest`，不要用系统 python。
10. **不修改** `docs/baseline/` 下任何文件（那是逐字节封存件，`.gitattributes` 已关闭行尾转换）。
11. 证据只存引用：记录定位、SHA-256、权限级别、保留期，**不复制正文**（基线 §3.2）。

---

## 2. 模块与接口（已钉死，不要另立结构）

```text
src/orca_ops/
  __init__.py
  cli.py            # orca-ops 入口：collect / reconcile / evaluate / report / doctor
  config.py         # 版本化 TOML 配置加载与校验
  storage.py        # SQLite 台账：schema、幂等写入、查询
  adapters/
    __init__.py
    orca_cli.py     # 只读 Orca CLI 适配 + 字段白名单投影
  ops/
    __init__.py
    reconciler.py   # Expected Occurrence 生成
    evaluator.py    # 指标公式求值（A01）
    report.py       # 只读 Markdown 报告
config/
  sources.toml      # 数据源定义与白名单字段
  metrics.toml      # 指标定义（ID、公式、窗口、缺失规则、版本）
  plans.toml        # 版本化计划 → Expected Occurrence 来源
tests/
  fixtures/         # 合成 fixture（JSONL/JSON），**不连真实 Orca**
```

**接口约定**（实现可微调签名，但语义不得变）：

| 模块 | 必须提供 | 语义 |
|---|---|---|
| `adapters/orca_cli.py` | `run_orca_json(args) -> (exit_code, payload)`；`collect_automations() -> list[Observation]`；`FIELDS_AUTOMATION: tuple[str, ...]` | **只允许**白名单只读子命令：`automations list`、`automations show <id>`、`automations runs --id <id>`。每条输出先经白名单投影，投影外的字段一律丢弃 |
| `ops/reconciler.py` | `build_expected_occurrences(plans, window) -> list[ExpectedOccurrence]` | 从 `config/plans.toml` 的版本化计划生成 occurrence：`automation_id / schedule_revision / scheduled_at / due_at / timezone / occurrence_kind(scheduled\|manual\|retry) / status(expected\|fired\|skipped_precheck\|missed\|unknown)` |
| `ops/evaluator.py` | `evaluate(metric_id, results) -> MetricResult` | A01 = 已确认触发的 occurrence 数 / N_expected；结果必须带 `window / n / d / exclusions / status(n\|d\|unknown) / as_of / metric_version / evidence_refs` |
| `ops/report.py` | `render(report_model) -> str` | 只读 Markdown；**顶部固定行** `ops_run_freshness`（行标识，非指标 ID，不计入 10 项 MVP 指标）显示 DQ01 的比值与分子/分母、最近成功采集时间、覆盖率、过期/缺失标注（基线 §7） |
| `storage.py` | `init_db(path)`、`upsert_observations(...)`、`upsert_occurrences(...)`、`upsert_metric_results(...)` | 三表：`observations` / `expected_occurrences` / `metric_results`。**唯一键**支撑幂等；`metric_results` 不得含自由文本正文 |
| `cli.py` | `orca-ops {collect,reconcile,evaluate,report,doctor}` | 默认只读；`--json` 输出机器可读结果；`doctor` 报告采集面可用性与覆盖率，**不做任何写入** |

**M1 本片只实现 A01 与 DQ01**。附件 A.2 的其余指标、A02/A04/A06/A07 一律**不实现**，
但 `config/metrics.toml` 的结构要能容纳后续指标（一个 ID 一条公式，带定义版本）。

---

## 3. 必须有的测试（合成 fixture，不连真实 Orca）

至少覆盖这些场景，每个都要有**可失败的断言**：

| # | 场景 | 期望 |
|---|---|---|
| T-a | 正常触发 | A01 分子分母正确 |
| T-b | 错过（无触发记录） | occurrence 标 `missed`，计入分母不计入分子 |
| T-c | 重复事件 / 重放 | 幂等，**不重复计数**（同一稳定 ID 落库一次） |
| T-d | 分页截断 | 采集显式记录 `truncated` 与已取页数，覆盖率可见，**不得假装全量** |
| T-e | 迟到记录 | 标记为迟到并触发受影响窗口重算，旧结果与修订原因保留 |
| T-f | 零分母 | 显示 `N/A`，**不显示 0 或 100%** |
| T-g | 样本不足 | 显示 `INSUFFICIENT_BASELINE` |
| T-h | **投影泄漏** | 用带 `lastAssistantMessage` / `prompt` / 正文类字段的假 CLI 输出，断言落盘记录**不含**这些字段 |
| T-i | 报告结构 | 报告首行是 `ops_run_freshness`；每条指标带窗口、n/d、as_of、定义版本、证据入口 |
| T-j | 非法输入 | 缺计划配置、未知 metric_id、坏 TOML → 明确报错退出，**不静默产出空报告** |

---

## 4. 交付物

1. `src/orca_ops/**` 实现（按 §2）
2. `config/{sources,metrics,plans}.toml`
3. `tests/**`（fixture + 上述场景）
4. `docs/decisions/0001-*.md`、`0002-*.md`、`0003-*.md` 各一条决策登记，
   格式：背景 / 决定 / 依据 / 决定人 / 时间 / 适用范围 / 被否方案。
   至少覆盖：①指标定义放在版本化 TOML 而非代码内 ②字段白名单投影的落地位置 ③occurrence 幂等键的取法
5. `docs/m1-slice1.md`：本片实现说明（怎么跑、产出什么、已知限制、未实现的指标清单）
6. 一个 git commit（分支名自取，**不要直接提交到 main**）

## 5. 验收

```bash
uv run pytest            # 全绿
uv run orca-ops doctor --json
uv run orca-ops report --json
```

- `doctor` 不得写入任何文件。
- `report` 能在合成 fixture 上产出含 `ops_run_freshness` 顶部固定行的 Markdown。
- 报告与台账里**搜不到**任何消息正文（用 `grep` 自查并把结果写进 `docs/m1-slice1.md`）。

## 6. 汇报要求

完成后**用 `orca orchestration reply --id <你的消息 id>` 回传**结论（不要只在聊天里说），
内容：实现了什么 / 测试结果（真实输出）/ 自查 grep 结果 / 已知限制 / 未实现的清单。
如果卡住：**不要跳过**，先定位根因并说明根因，再给最小可验证进展。
