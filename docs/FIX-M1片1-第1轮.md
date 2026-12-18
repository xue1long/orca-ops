# 修复任务书：M1 垂直切片 1 第 1 轮（11 项，一轮改完）

**基线**：`docs/baseline/`（正文 + 附件 A–D）
**被修提交**：`49c7322`（分支 `orca-ops-dev/m1-automation-a01-readonly`）——**不要改写它**，在它之上开新分支提交
**工作区**：沿用你原来的工作区 `C:/Users/HP/orca/workspaces/orca-ops/goosefish`
**来源**：秘书办独立复验 + 安全部角色复核 + 安全专项复核 worker（运行时取证）+ QA 独立复核 worker，五方合并。
**其中 F12、F13 是 QA 复核员发现、秘书办未察觉的两条严重问题，优先修。**

---

## 0. 规则

1. **一轮改完 14 项**，每项都要有对应测试。改完跑 `uv run pytest` 并把真实输出写进报告。
2. **不扩大范围**：本轮仍只做 A01/DQ01 + occurrence 对账。**不要**实现 A02/A04/A06/A07/R01/R06a-c、
   Signal/Issue/Repair/ApprovalRef、自动修复、派发开关、`OrcaWriteGateway`（基线 §2.2 非目标）。
3. **保持已验证成立的行为**：逐对象字段白名单、`unknown` 不折成 0、分母 0 显示 N/A、
   `doctor` 不改台账、报告首行 `ops_run_freshness`、manual 运行不进 scheduled A01 分子分母。
   修的时候**不要**把这些改回去。
4. **正文纪律不变**：不落正文、不存凭据原值、证据只存引用。
5. 提交到**新分支**（如 `orca-ops-dev/m1-automation-a01-readonly-fix1`），一个提交或少量提交均可，
   **不要** force push、不要改写 49c7322、不要合并到 main。

---

## F1（高）`--window` 是自由文本注入路径

**现象**：`uv run orca-ops evaluate --metric A01 --window '机密正文-ABC123' --json` 后，
该哨兵**原样**出现在 SQLite 的 `metric_results.window`，并**原样**出现在 `report` 的 Markdown 与
JSON `model` 里。`--window` 在 `cli.py` 只有默认值、**无任何校验**。

**证据**：安全复核 worker 实测；`cli.py` 的 `--window` 参数定义与 `evaluate(..., window=window)` 落库路径。

**要求**：`--window` 必须匹配**受限语法**（业务时区窗口标识或配置里声明过的窗口名，
例如 `2026-12-19 Asia/Shanghai` 这类受控形式），拒绝任意自由文本。
拒绝时：**退出码非 0**、错误消息**不回显原值**、**不写任何文件**（不建台账、不写结果行）。
同时给窗口标识加长度上限。

## F2（高）`--start` / `--end` 解析失败时回显输入原值

**现象**：`--start bad-start` 与 `--end '机密正文-ENDXYZ'` 都以退出码 2 失败，
但**报错文本回显了输入原值**（后者还被做了一次 `Z → +00:00` 替换，仍可还原原文）。

**要求**：时间参数解析失败时，错误消息**只说"不是合法 ISO 时间"这类结构性信息**，不回显原值；
对输入加长度上限。解析失败时不得写入任何 occurrence（现状已符合，保持）。

## F3（高）失败路径先建库后校验

**现象**：`reconcile` 在**新的数据库路径**上执行 `init_db`（创建 SQLite 文件）**之后**才解析
`--start/--end`；当时间参数非法时命令退出码 2 失败，但**台账文件已经被创建**。
错误发生在「初始化台账之后、解析时间之前」。

**要求**：**先解析校验、后建库**（fail before side effect）。非法输入时不得留下任何文件。
同样检查 `collect` / `evaluate` 是否有"先建库后校验"的同类问题。

## F4（中高）未知 trigger 原样进台账，且异常回显

**现象**：`trigger` 在 run 投影白名单里（`orca_cli.py` 的 `FIELDS_RUN`），
因此 Orca 记录的 **trigger 原始字符串会原样落进 observations 台账**；
`occurrence_kind_from_trigger` 抛异常时又把它拼进错误文本。

**要求**：
- 投影时对 trigger 做**归一化 + 约束**：识别为 scheduled/manual/retry 的映射到 `occurrence_kind`；
  未能识别的**不要把原值落库**，只落一个受限标记（例如 `unknown`）并保留一个**截断且字符集受限**的
  摘要（用于排查），长度上限明确。
- 异常消息**不回显 trigger 原值**。
- 加测试：构造一个超长/含异常字符的 trigger，断言台账与异常文本里都没有原值。

## F5（中高）采集不跟页，`pages_fetched` 恒为 1

**现象**：`collect_runs` 只调用一次 `orca automations runs --id <id>`（**不传 `--cursor`**），
`pages_fetched` 硬编码为 `1`。当前真实数据里 `orca automations runs` 支持 `--cursor` 分页，
且 Orca 自己在首屏返回 `nextCursor` 并告警「Showing 100 of 187 Dispatches」。
现状**正确地标记了** `collection_truncated=True`（这点保留），但**从不取后续页**，
所以历史越长、采集越不完整，而 A01 的分子分母都建立在不完整数据上。

**要求**：**跟页直到取完**（用 `--cursor`），把真实页数写进 `pages_fetched`，
并区分「已跟完」与「仍被截断」两种状态（后者要有明确标记与可见性，不得静默）。
加测试：多页 fixture 下断言页数正确、记录无重复、截断状态如实标注。

## F6（高）A01 的指标定义不满足基线 §6 的记录清单

**现象**：`config/metrics.toml` 的 `[metrics.A01]` 只有
`formula / version / window / missing_rule / minimum_sample`。
基线 §6 要求「指标须记录版本、定义、公式、**源字段与证据索引**、**窗口与时区**、样本量、
**纳排规则**与缺失规则、**阈值**及 owner」。缺三样：
- **纳排规则**（最要紧）：**只有已过 grace 的槽位才进分母**，未到期与 grace 期内槽位不进分母——
  这条规则现在**只存在于代码和文档散文里，没写进指标定义**，读者无法从定义看出 d 为什么是 1。
- **源字段与证据索引**：A01 用到哪些台账字段、证据如何定位。
- **窗口与时区**：`window` 现在是占位符字符串 `"configured UTC interval"`，
  而实际用的是业务时区日窗、存储 UTC。要写清口径与转换。
- **阈值与 owner**：本轮若尚无阈值与具名 owner，写明"待指定"并指向基线 §9 的开放项。

## F7（高）被排除的槽位没有记录

**现象**：`metric_results.exclusions_json` 恒为 `[]`。实测该窗口有 **25 个槽位被排除在分母外**
（P1 的 24 个 hourly 槽位中 23 个 pending/未到期 + P2 的 1 个 daily 槽位 pending），
但排除信息一条都没记。

**要求**：记录被排除的槽位（数量与原因分类，至少区分"未到期/仍在 grace 内"与其他原因），
并在报告里显示**排除数**（基线 §7：每个数字要显示窗口、n/d、unknown 与排除数）。
注意与"unknown"分开：unknown 是状态，exclusion 是纳排。

## F8（高）指标结果没有证据引用

**现象**：`metric_results.evidence_refs_json` 恒为 `[]`。基线 §6 要求「每条结果带窗口、n/d、
排除项、as_of、定义版本与**证据**」。

**要求**：至少引用**分母侧**的 occurrence 证据（`n=0` 时也要能指出分母由哪些 occurrence 构成），
分子侧的引用保留。证据只存引用（稳定 ID / 路径 / sha256），**不存正文**。

## F9（中）`providerSessionId` / `attribution` 的实现与文档不一致

**现象**：`docs/m1-slice1.md` 写「`providerSessionId` 与 `attribution` 只存 SHA-256 引用」。实际：
- `FIELDS_USAGE` **不含**这两个字段 → 它们在 `usage` 内被**丢弃**；
- 哈希逻辑只作用于 run **顶层**同名键，而**真实 run 记录顶层没有这两个键**
  （实测：4 条真实 run，顶层各 0 条；`usage` 内各 2 条）→ 哈希路径**从未触发**。

**秘书办裁定**：以「只存引用、不存原值」这条既定口径为准 →
**把 `usage` 内的这两个字段也纳入哈希**（字段名改为 `usageProviderSessionIdHash` 之类，语义清晰），
顶层哈希路径保留但**加注释说明当前真实记录不含顶层键**；
同步**修正 `docs/m1-slice1.md` 的表述**，不得再声称与实际行为不符。

## F10（中）报告 `--json` 的 `model` 比 Markdown 多带结构字段

**现象**：`report --json` 同时返回 `markdown` 与 `model`，`model` 里含 Markdown 未显示的
freshness 与 occurrence 元数据字段。

**要求**：确认这些多带字段**不承载正文**（应为纯结构/计数/标识）。
若确认无正文，则在报告与文档里**明确写出**"model 是 Markdown 的超集，只多结构字段"；
若有任何字段可能承载正文，立即剔除。

## F11（低）`doctor` 产生 `__pycache__` 文件

**现象**：`doctor` 不改台账（已验证），但会在工作区生成 10 个 `__pycache__` 文件（Python 默认行为）。

**要求**：`__pycache__/` 已在 `.gitignore` 中（保持）。在 README 或 `docs/m1-slice1.md` 里
**显式声明**这是预期的一次性副作用、不构成对台账的写入。
（若能低风险地关掉字节码写入更好，但不要为此引入新依赖。）

---

## F12（严重 · QA 复核员发现）A01 的窗口根本没有参与筛选

**现象**：`cli.py` 的 evaluate 分支把**台账里全部** occurrence 传给 evaluator；
`evaluator.py` 只把 `window` **写进结果**，**没有按窗口过滤 occurrence**。
反例实测：对**同一份台账**分别跑 `--window '2026-12-19 Asia/Shanghai'` 与
`--window EMPTY-REVIEW-CHECK`，**两者都返回 `n=0, d=1`**。
即：窗口只是个标签，任何窗口算出来的都是"整份台账"的结果。

**要求**：
- evaluator **必须按窗口筛选**参与计算的 occurrence（业务时区窗口 → UTC 区间 → 槽位归属）。
- 空窗口/不匹配窗口必须得到**空集**（`d=0` → N/A），而不是回退到全量。
- 加测试：同一台账、两个不同窗口，断言 n/d **不同**且各自只覆盖本窗口；
  再加一个窗口外的哨兵 occurrence，断言它不出现在任何窗口的分子分母里。
- 报告里显示的窗口必须与实际筛选用的窗口一致（与 F6/F7 一起改）。

## F13（严重 · QA 复核员发现）截断采集没有传递为 collection gap → 把"没采到"记成了"missed"

**现象**：适配器**确实**记录了 `collection_truncated` 与 `pages_fetched`（这一步是对的，保留），
但 CLI 的对账调用**没有把采集完整性传给 reconciler**（`cli.py` 的 reconcile 分支未传 `collection_complete`），
而 reconciler **默认它是 `True`**。结果：**当某槽位没有匹配到运行记录时，它被记为 `missed`
而不是 `unknown`**。反例实测：默认状态为 `missed`，显式传 `collection_complete=False` 才是 `unknown`。

**这直接违反基线 §1.2 第 2 条「不伪造证据」与 §3.3 第 4 条「未采集到不是未发生」**：
采集被截断时，缺记录只能说明**没采到**，不能断言**没发生**。

**要求**：
- 采集完整性必须**从适配器一路传到 reconciler**：有 `collection_truncated=True` 的采集，
  其覆盖范围内的缺记录槽位必须落为 **`unknown`**，且**不得**落为 `missed`。
- 反过来，**采集完整**时缺记录才是 `missed`。
- 报告必须显示 `pages_fetched` 与截断状态（基线 §3.3 第 4 条要求记录缺页与水位），
  并且在存在截断时**显式提示指标不完整**。
- 加测试：构造"截断采集 + 某槽位无运行"的 fixture，断言状态是 `unknown` 而**不是** `missed`；
  再构造"完整采集 + 同样缺记录"，断言才是 `missed`。这是本轮**最重要的回归测试**。

## F14（中 · QA 复核员部分未完成）迟到事件修订路径未能独立确认

**现象**：QA 复核员对 C3（迟到记录触发受影响窗口重算、旧结果与修订原因保留）标为 **UNKNOWN** ——
台账里有 `supersedes` / `revision_reason` 字段，evaluate 分支也有相关逻辑，
但复核员未能独立确认其行为。

**要求**：本轮**不必**扩展实现，但请在 `docs/m1-slice1.md` 里**明确写出**该路径的当前行为与边界
（什么情况下会重算、什么情况下不会），并加一条测试覆盖"迟到记录到达后结果被修订且保留修订原因"。
如果发现实现与基线 §3.3 第 5 条不符，**写进报告**，不要自行扩大范围改动。
）

---

## 交付物

1. 14 项全部修复，每项配测试；`uv run pytest` 真实输出全绿（请贴出来）。
2. `docs/m1-slice1.md` 更新：修正 F9 的表述、补 F10/F11 说明、补 11 项的逐条落地说明。
3. `docs/decisions/` 补一条决策记录（编号 0004）：**自由文本入参的校验边界**
   （`--window` 的受限语法、时间参数不回显、trigger 归一化与摘要、失败先校验后建库）。
4. 一个新分支 + 提交。**不要**改写 `49c7322`，**不要**合并 main。

## 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。
不要用 `orca orchestration reply`（那是 Bot 角色的机制，你 inbox 里没有那条消息）。

报告里必须包含：11 项各自的「改了什么 / 测试断言 / 真实测试输出」；
以及你**没有**改但认为该改的地方（写进待办，不要擅自扩大范围）。

卡住就写清卡在哪一步、需要什么才能继续，**不要跳过**。
