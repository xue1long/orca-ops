# M1 垂直切片 1：Automation → A01 → 只读报告

## 实现范围

本片实现 Orca Automation 元数据与 run 记录的只读采集、字段白名单投影、SQLite 幂等台账、版本化计划对账、A01、DQ01 新鲜度行和只读 Markdown 报告。`orca-ops` CLI 是台账的唯一写入入口；`doctor` 与 `report` 只读。运行时依赖只有 Windows 时区数据库包 `tzdata`，指标与计划用 stdlib `tomllib` 读取。

Automation 列表与 run JSON 在适配器内存中立即投影。run 投影逐层允许字段；`title`、`outputSnapshot.content`、`precheckResult.stdout/stderr/command`、任意 prompt/消息字段不落盘；`providerSessionId` 与 `attribution` 只存 SHA-256 引用。预检仅保留 `exitCode`、`timedOut`、`durationMs`。`completed` 对应 fired，`skipped_precheck` 对应 occurrence 状态 skipped_precheck；非零退出码或超时也映射为 skipped_precheck。缺状态为 unknown。

## 配置和口径

`config/plans.toml` 固定两条已实测计划：P1 hourly（`FREQ=HOURLY;BYMINUTE=0`）与 P2 daily（`FREQ=DAILY;BYHOUR=3;BYMINUTE=7`），业务时区均为 `Asia/Shanghai`，schedule_revision 为 1，宽限期 5 分钟。`ZoneInfo` 在业务时区生成计划槽位，存储为 UTC。槽位的幂等身份是 `(automation_id, schedule_revision, scheduled_at UTC)`；仅 trigger=scheduled 且 `scheduledFor` 与槽位相符的 run 才能确认该 occurrence。宽限期内没有 run 时标记 expected/pending；超过 grace 才标 missed。manual、retry 与当前计划外的 scheduled run 保留为额外 occurrence，不进入 scheduled A01 的分子或分母。

## 真实试点采集与对账

执行时间：2026-12-19 00:30 左右（Asia/Shanghai）。真实只读命令及输出：

```text
uv run orca-ops collect --automation-id a87c384f-8137-4c31-bac7-71e76963b2de --automation-id 897afe1e-0066-441c-a45f-c74d3a7382ce --json
{"observations_upserted": 6}

uv run orca-ops reconcile --start 2026-12-18T16:00:00Z --end 2026-12-19T16:00:00Z --json
{"occurrences_upserted": 29}

uv run orca-ops evaluate --metric A01 --window '2026-12-19 Asia/Shanghai' --json
{"metric_id":"A01","window":"2026-12-19 Asia/Shanghai","n":0,"d":1,"status":"n/d","metric_version":"1.0"}
```

本窗口按当前权威计划生成：P1 24 个 hourly 槽位（1 missed、23 pending），P2 1 个 daily 槽位（1 pending）。截至本次采集时，P1 00:00 槽位已过 grace，进入分母；P2 03:07 槽位尚未到点，仍 pending，不提前计分母。A01 = **0/1 = 0%**。该窗口内计划匹配的 completed 数为 0，skipped_precheck 数为 0；计划外历史 run 中 completed 2 条、skipped_precheck 2 条、manual 1 条。P1 manual run `6154537a-3a4f-4ffa-b6dc-8001b4945632` 明确显示在报告“Plan-external runs”，不计入 A01。P2 的三条 scheduled run 来自临时两分钟试跑节奏，`scheduledFor` 不落当前 daily 03:07 槽位，因此作为计划外运行保留；其中 completed 1、skipped_precheck 2。两条旧 skipped 样本的 stderr 已排除，不参与状态判断。

报告最上方固定行示例：

```text
ops_run_freshness | DQ01 100% (1/1) | last_success=2026-12-18T16:39:13.904652+00:00 | coverage=1/1 | fresh
```

freshness 行是 DQ01 展示，不是新增 MVP 指标。空台账会显示 `N/A`；0 分母不显示 0% 或 100%。grace 内未到期槽位显示 pending，不判 missed。报告显示每条指标的窗口、n/d、状态、as_of、定义版本和证据引用。

## 验证

合成 fixture 测试覆盖 fired/missed、稳定键重放、分页截断元数据、迟到重算修订保留、零分母、样本不足、正文投影泄漏、报告结构、坏配置/未知指标、manual 隔离和 Asia/Shanghai grace 槽位。
另以 `tests/fixtures/report-model.json` 运行 `uv run orca-ops report --fixture tests/fixtures/report-model.json --json`，首行标识和 A01 输出正确，fixture 中额外放置的标题/正文哨兵被报告投影丢弃。

```text
uv run pytest
13 passed
```

验收命令 `uv run orca-ops doctor --json` 与 `uv run orca-ops report --json` 均可运行。doctor 实际输出状态 `ok`、CLI 可用、plan_count=2、metric_ids=A01/DQ01、coverage=1/1；运行前后台账 SHA-256 相同（`doctor_ledger_hash_unchanged=True`）。report 只读打开台账，实际 Markdown 首行是 `ops_run_freshness | DQ01 100% (1/1) | last_success=2026-12-18T16:39:13.904652+00:00 | coverage=1/1 | fresh`。

正文泄漏自查（已投影台账与报告输出）：

```text
正文哨兵扫描：docs/decisions、docs/baseline、data、实际 Markdown 报告均无匹配（rg exit 1）。
SQLite 字段与哨兵扫描：observations.payload_json 未发现正文键或正文哨兵；metric_results 仅含计数、状态、引用和版本字段。
```

## 已知限制

- `automations list` 的 CLI 接口没有分页选项；适配器检查返回的 `truncated`/`hasMore`/`nextCursor` 标记，并在台账中记录截断与已取页数。当前命令只取一页；不能把 CLI 未提供的后续页假装为完整覆盖。
- 计划 occurrence 生成支持本片两种 RRULE 语义（HOURLY/BYMINUTE、DAILY/BYHOUR/BYMINUTE）；其他规则明确拒绝。
- 真实试点结果是一个采集时点快照；试跑期间修改过的 P2 两分钟 schedule 不属于当前 plan revision，运行作为计划外额外记录。
- acceptance predicate 目前只登记版本化引用，不执行谓词；不从 precheck stdout/stderr 或输出正文推断验收结果。
- 不包含 OrcaWriteGateway、自动派发、自动修复、全量 40 字段、状态迁移台账或附件 A 扩展指标。

## 未实现指标

除 A01 与顶部 DQ01 freshness 展示外，未实现 A02、A04、A06、A07、R01、R06a、R06b、R06c 及附件 A 的其余扩展指标。也未实现 Signal、Issue、Repair、ApprovalRef、自动修复或全量 MVP 数据契约。
