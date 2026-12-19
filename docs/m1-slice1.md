# M1 垂直切片 1：Automation → A01 → 只读报告

## 实现范围

本片实现 Orca Automation 元数据与 run 记录的只读采集、字段白名单投影、SQLite 幂等台账、版本化计划对账、A01、DQ01 新鲜度行和只读 Markdown 报告。`orca-ops` CLI 是台账的唯一写入入口；`doctor` 与 `report` 只读。运行时依赖只有 Windows 时区数据库包 `tzdata`，指标与计划用 stdlib `tomllib` 读取。

Automation 列表与 run JSON 在适配器内存中立即投影。run 投影逐层允许字段；`title`、`outputSnapshot.content`、`precheckResult.stdout/stderr/command`、任意 prompt/消息字段不落盘。顶层 `providerSessionId` / `attribution`（目前真实 run 顶层没有这两个键）以及 `usage` 内的同名字段只存 SHA-256 引用，usage 引用字段名带 `Hash` 后缀。预检仅保留 `exitCode`、`timedOut`、`durationMs`。trigger 归一化为受限类别，未知 trigger 不存值，只存 `triggerSummaryHash`。`completed` 对应 fired，`skipped_precheck` 对应 occurrence 状态 skipped_precheck；非零退出码或超时也映射为 skipped_precheck。缺状态为 unknown。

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

`--window` 只接受 `YYYY-MM-DD IANA/Timezone` 业务日标识，例如 `2026-12-19 Asia/Shanghai`；计算先将本地日界转换为 UTC，再按 `scheduled_at` 归属槽位。空窗口为 d=0 / N/A，绝不回退到全台账。A01 分母只纳入已过 grace 的计划槽位；pending/grace 槽位记录为排除项，unknown 保持独立状态。结果证据引用含窗口内 occurrence 的 run 引用；槽位本身由稳定 occurrence key/ID 定位。

report `--json` 的 `model` 是 Markdown 的超集，只多纯结构字段（freshness、采集页数/截断标记、occurrence 计数、标识和引用）；没有正文、凭据或运行输出。

`doctor` 是只读操作，不改台账；Python 可能在工作区生成被 `.gitignore` 忽略的 `__pycache__/` 字节码缓存，这是预期的一次性副作用，不属于台账写入。

采集 runs 会按 `nextCursor` 跟取全部页面并按 run ID 去重；无 ID 记录按投影内容的规范化哈希去重。结果记录真实 `pages_fetched`。若接口仍报告截断、缺少后续 cursor 或 cursor 异常，保留 `truncated=true`，报告显示页数并提示 A01 数据可能不完整。

完整性按每个计划槽位判断：候选为同 automation 且 `observed_at >= grace_until` 的观测。候选为空时为 `unknown`；候选中只要存在一条 `truncated=0` 的完整观测，且槽位没有匹配 run，就判 `missed`；候选全被截断时为 `unknown`。取证依据优先选时间最新的完整观测；若没有完整观测，则选最新的截断观测作为 `unknown` 的依据。观测行保存所用 `completeness_observed_at` 和 `completeness_truncated`，报告逐槽位显示依据时间/状态；数据库列是截断状态唯一真值，payload 中的同名值不参与判定。

对账遇到无法解析的 observation payload 时继续处理其他观测，但将该行按数据库中的 automation ID 和时间作为截断/未知完整性证据，避免把损坏记录造成的缺 run 误判为 missed。损坏行条数及 automation ID 列表以 `observation_parse_failures` / `parse_failure_automation_ids` 结构化呈现在 `doctor --json` 与报告中；报告 Markdown 显示失败条数与 ID。

采集器只将明确的空 list 视为零条记录；响应缺少 `runs` / `automations` 字段、字段不是 list、记录不是对象或命令退出失败都会报错。列表层或 runs 子采集失败会为受影响的 automation 写入 `collection_failed=true`、`collection_truncated=true` 的失败观测，该观测可供诊断但不能作为完整性证据；失败计数与 automation ID 在 collect 输出、`doctor --json` 和报告 JSON/Markdown 中可见。配置校验失败发生在工作开始前，必须零副作用且不创建台账；采集失败代表已尝试工作，允许创建台账留下失败证据。列表层失败后可继续 reconcile：失败观测本身不会把槽位判为 missed；此前完整采集仍是其观测时间覆盖范围内的有效证据，失败状态同时保持可见。该边界与续接行为见 ADR 0008。

## 本轮逐项修复

- F1：窗口仅接受日期与 IANA 时区组成的业务日标识，限制长度；拒绝时不建库且不回显。
- F2：start/end 限制长度；错误只报告 ISO 时间格式，不包含输入。
- F3：reconcile 在打开可写数据库前解析时间；collect 在成功采集后才写库，evaluate 在验证指标和窗口后才写库。
- F4：trigger 归一化到 scheduled/manual/retry/unknown，未知值仅以 SHA-256 哈希引用入库，异常不回显原值。
- F5：runs 跟随 nextCursor 分页、按 ID 去重，记录实际页数；无法跟完时保留 truncated 标志。
- F6：A01 定义补充公式说明、来源字段、证据索引、业务日窗口/时区、纳排及缺失规则，阈值和 owner 标记待指定并指向基线 §9。
- F7：每项结果记录 grace/pending、非 scheduled/unplanned 等排除类别和数量；报告显示排除数。
- F8：结果引用窗口内分母 occurrence 的稳定 key/ID，并保留可用的 run 证据引用。
- F9：usage 内 providerSessionId / attribution 仅以带 Hash 后缀的 SHA-256 引用持久化；顶层哈希路径保留。
- F10：report JSON model 只增加结构化字段；正文、凭据和运行输出均不进入 model。
- F11：doctor 不写台账；Python 字节码缓存是已忽略且已说明的预期副作用。
- F12：A01 按受控业务日窗口筛 occurrence，窗口外记录不计入任何分子或分母；空窗口为 N/A。
- F13：采集完整性按槽位的 grace 时间界与数据库截断列判定；报告保存并展示每槽位的证据时间和状态。
- F14：操作者再次评估有迟到证据的同一窗口时重算；新结果不同时保留 supersedes 与 revision_reason。不会自动扫描、触发重算或重算其他窗口。

## 验证

合成 fixture 测试覆盖前序修复及 G1–G6：槽位级完整性证据、损坏观测计数和 unknown、未知 trigger 哈希、异常脱敏、无 ID 去重、数据库截断列权威，以及原有 fired/missed、幂等、零分母、样本不足、manual 隔离和 Asia/Shanghai grace 槽位。
另以 `tests/fixtures/report-model.json` 运行 `uv run orca-ops report --fixture tests/fixtures/report-model.json --json`，首行标识和 A01 输出正确，fixture 中额外放置的标题/正文哨兵被报告投影丢弃。

完整测试真实输出：

```text
uv run pytest
................................                                         [100%]
32 passed in 1.00s
```

验收命令 `uv run orca-ops doctor --json` 与 `uv run orca-ops report --json` 均可运行。doctor 实际输出状态 `ok`、CLI 可用、plan_count=2、metric_ids=A01/DQ01、coverage=1/1；运行前后台账 SHA-256 相同（`doctor_ledger_hash_unchanged=True`）。report 只读打开台账，实际 Markdown 首行是 `ops_run_freshness | DQ01 100% (1/1) | last_success=2026-12-18T16:39:13.904652+00:00 | coverage=1/1 | fresh`。

正文泄漏自查（已投影台账与报告输出）：

```text
正文哨兵扫描：docs/decisions、docs/baseline、data、实际 Markdown 报告均无匹配（rg exit 1）。
SQLite 字段与哨兵扫描：observations.payload_json 未发现正文键或正文哨兵；metric_results 仅含计数、状态、引用和版本字段。
```

## 已知限制

- `automations list` 的 CLI 接口没有分页选项；此限制仅涉及 automation 列表。run 列表按 cursor 跟页。
- 计划 occurrence 生成支持本片两种 RRULE 语义（HOURLY/BYMINUTE、DAILY/BYHOUR/BYMINUTE）；其他规则明确拒绝。
- 真实试点结果是一个采集时点快照；试跑期间修改过的 P2 两分钟 schedule 不属于当前 plan revision，运行作为计划外额外记录。
- acceptance predicate 目前只登记版本化引用，不执行谓词；不从 precheck stdout/stderr 或输出正文推断验收结果。
- 迟到事件仅在操作者再次对同一窗口运行 `evaluate` 时触发重算；当已有该窗口结果、出现 `late=true` occurrence 且新结果 ID 不同，写入 `supersedes` 与 `revision_reason`。不会自动发现迟到事件、自动派发重算，也不会重算其他窗口；未提供其 occurrence 的窗口仍需显式运行。
- 不包含 OrcaWriteGateway、自动派发、自动修复、全量 40 字段、状态迁移台账或附件 A 扩展指标。

## 未实现指标

除 A01 与顶部 DQ01 freshness 展示外，未实现 A02、A04、A06、A07、R01、R06a、R06b、R06c 及附件 A 的其余扩展指标。也未实现 Signal、Issue、Repair、ApprovalRef、自动修复或全量 MVP 数据契约。

## 配置校验与保守缺省

`plans.toml` 在创建或打开可写台账前加载并语义校验。根字段仅为可选 `version` 和 `plan`；每项必填字段为 `automation_id`、`schedule_revision`、`timezone`、`rrule`、`grace_minutes`、`acceptance_predicate_ref`，可选字段为 `workspace_mode`、`precheck`。`version` 为数字点分版本；两个标识字段为 1–128 字符受限标识；`schedule_revision` 为正整数或 1–128 字符受限标识；`grace_minutes` 为 0–10080 整数；`timezone` 为已安装 IANA 时区；`rrule` 为至多 128 字符且无重复键的支持形式（HOURLY 可含 BYMINUTE 0–59；DAILY 必含 BYHOUR 0–23、可含 BYMINUTE 0–59）；`workspace_mode` 仅可为 `existing`；`precheck` 为至多 128 字符的相对命令标识。

`metrics.toml` 的每个 `[metrics.<id>]` 必须包含 `formula`、`version`、`window`、`missing_rule`，允许的完整字段清单为：`formula`、`version`、`definition`、`source_fields`、`evidence_index`、`inclusion_rule`、`window`、`timezone`、`missing_rule`、`minimum_sample`、`threshold`、`owner`。上述文本字段（formula/version/definition/evidence_index/inclusion_rule/window/timezone/missing_rule/threshold/owner）必须是 1–2048 字符的可打印文本且不含控制字符；`source_fields` 必须是 1–128 个元素的数组，每项为 1–256 字符可打印文本；`minimum_sample` 若提供必须是有限且大于等于 1 的数值，拒绝 `inf` / `nan`，布尔值不算数值。未知字段拒绝。所有校验错误只给出文件名、字段和约束，不回显值。配置校验在任何可写数据库打开前执行；配置错误不创建台账。

采集尝试与 run 观测分开存储：`collection_attempts` 追加记录每一次 automation 的采集结果（automation ID、时间、完整性、截断与失败状态）；`observations` 以 `run:<run-id>` 幂等保存 run 观测。同一 run 重采只更新该 run 的观测，不增加重复行；任何新的采集尝试都不覆盖已有尝试或 run 观测。reconcile 使用 automation 的全部历史尝试判定槽位；doctor/report 的当前采集状态按每 automation 最新尝试展示，失败计数与 ID 汇总保留历史失败。记录会增长，保留策略待定；删除或压缩须按基线 §3.3 第 7 条由用户批准。

## 片 2 待办

1. `minimum_sample` 的 `inf` / `nan` 有限性校验已在本轮修复并有回归测试。
2. printable 正则目前排除 ASCII 控制符，尚未覆盖 bidi、零宽等 Unicode 格式符；片 2 明确字符口径并增加样例。
3. F12 缺少 `end` 边界样例：用例钉住 `instant == end` 是否应排除。
4. allowlist 目前只限制字段名；automation `name`、run `workspaceDisplayName` 等外部自由文本没有字符/长度校验并会进入 observation JSON；片 2 决定保留策略并增加输入边界测试。
5. allowlist 逐子对象穷举的变异检验尚未执行。

槽位没有到期后逐槽采集观测时，缺省状态为 `unknown`。完整采集足以证明其观测时刻不存在该运行；截断采集永远不能证明缺失。旧的 automation 级完整性开关已删除。
