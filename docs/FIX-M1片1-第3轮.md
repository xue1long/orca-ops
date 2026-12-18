# 修复任务书：M1 片 1 第 3 轮（6 项，均为复审新发现）

**基线提交**：`514116a`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix2`，含 F15 脆测试修复，`pytest` 26 passed）
**工作区**：沿用 `C:/Users/HP/orca/workspaces/orca-ops/goosefish`
**来源**：独立复审 worker（审 `fb2c7bd`）+ 秘书办逐条独立复验（六项**全部复验成立**）

> 前两轮的问题（`fb2c7bd` 的 F1–F14、`514116a` 的 F15）已修完并经秘书办独立复验通过。
> 本轮修的是**复审新发现**的六项。**不要扩大范围**：仍只做 A01/DQ01，不实现 A02/A04/A06/A07 等。

---

## G1（严重）采集完整性是**按 automation 的最新一次观测**判定，不是按 slot 的时间覆盖

**现象**：`cli.py` 的 reconcile 分支把观测整理成 `collection_by_automation[automation_id] = (observed_at, truncated)`，
再取"最新一次观测未截断"的 automation 集合 `complete_automation_ids` 交给 reconciler。
问题：**判定粒度是 automation，不是 slot**。
- 一次**旧的完整**采集 + 一次**新的截断**采集 → 新截断会覆盖旧完整（这部分行为对），
  但反过来，**旧的完整采集无法覆盖更新的截断状态**；
- 更根本的是：某 slot 是否"被采到"，应当取决于**是否存在一次在该 slot 到期之后发生的采集、且那次采集是完整的**。
  现在只看"最新一次"，于是**不在最新采集覆盖范围内的 slot** 会被按该 automation 的最新状态一刀切判 `unknown`。

**要求**：把完整性判定改成**按 slot 的时间覆盖**：
- 对每个 planned slot，取该 automation **在 slot 到期时刻之后**的那次观测（observed_at ≥ slot 的 due/grace 界）；
- 该次观测未截断 → 该 slot 缺记录时可判 `missed`；
- 该次观测已截断 → 判 `unknown`；
- **根本不存在**这样的观测（从未在该 slot 到期后采过）→ 判 `unknown`（不是 `missed`）。
- 报告里要能看出每个 slot 的 completeness 依据（用哪次观测判的），至少要能区分
  "missed（已完整采集过）" 与 "unknown（未完整采集 / 从未在该 slot 后采集）"。

## G2（严重）解析失败的观测被**静默丢弃**

**现象**：`cli.py` 的 reconcile 分支里 `except json.JSONDecodeError: continue` ——
某条观测的 payload 解析失败时，这条观测被**直接跳过**，不计数、不记录、不报错。
后果：该 automation 根本不会进入 `collection_by_automation`，其所有 slot 会被当成"从未采集"，
而报告与台账里**看不出这里有一条观测读取失败**。

**基线依据**：正文 §3.3 第 4 条明确要求「记录缺页、水位、来源心跳、**解析失败**、拒绝访问、最后成功时间与过期数据」。
**"解析失败"是要被记录的，不是要被吞掉的。**

**要求**：
- 解析失败的观测必须被**显式记录**：至少记录条数与涉及的 automation（可用 ID，不含自由文本），
  并在 `doctor` 与报告里可见（"N 条观测解析失败"这类结构化计数）。
- **不得**因此静默改变完整性判定：解析失败的那次采集，其覆盖范围内的 slot 应判 `unknown`。
- 明确选择：继续处理其余观测，但**必须留下可见的失败痕迹**；或者直接失败退出并给出清晰错误。
  两种都可以，但**不能是当前的"静默 continue"**。
- 加测试：构造一条 payload 损坏的观测，断言失败被计数且该 automation 的 slot 判 `unknown` 而非 `missed`。

## G3（高）`trigger_summary` 不是脱敏摘要，合法字符组成的敏感值会原样入库

**现象**：`orca_cli.py` 的 `trigger_summary` 用
`re.sub(r"[^A-Za-z0-9 _.-]", "?", original)[:48]` 处理未知 trigger。
这是**字符过滤**不是脱敏：像 `Password123 SECRETKEY` 这种**只含合法字符**的敏感值会原样进入台账。

**要求**：不要把未知 trigger 的**值**落库。
**秘书办裁定**：与 `providerSessionId`/`attribution` 同一口径 —— 只落**哈希引用**
（如 `triggerSummaryHash`），不落原值、不落字符过滤后的近似值。
理由：过滤后的近似值仍可能泄露；哈希既能关联排查，又不泄露原文。
同时保留 `trigger` 字段的归一化值（`scheduled`/`manual`/`retry`/`unknown`）。
加测试：断言台账里**既没有原值、也没有过滤后的近似值**，只有哈希。

## G4（高）配置里的自由文本仍会从异常回显出来

**现象**：`reconciler.py` 的 `raise ValueError(f"unsupported plan recurrence: {plan['rrule']}")`
把**配置里的自由文本**（rrule）拼进异常；`config.py` 的异常里也带配置路径。CLI 捕获后直接打印异常文本，
于是配置里的内容会出现在 stderr 与可能的日志里。

**要求**：
- 异常消息**不回显配置提供的自由文本**。可以包含**标识类**信息（如 plan 的 automation_id、字段名、
  允许的取值集合），但不要包含 rrule/路径这类自由文本。
- 配置路径若必须出现在错误里，只保留**文件名或目录名**，不保留完整绝对路径。
- 加测试：构造一份含敏感字符串的 rrule，断言 stderr 与异常文本里不含该字符串。

## G5（中）缺 `id` 的记录不去重

**现象**：`collect_runs` 里 `if identity and identity in seen: continue` ——
`id` 缺失的记录 `identity` 为空，**不进入去重集合**，会被无条件重复加入。

**要求**：缺 `id` 时用**回退身份**去重（例如对投影后记录做规范化哈希）。
加测试：构造重复的无 id 记录，断言只落一条。

## G6（中）完整性状态必须能从台账本身恢复，不能依赖 payload 里恰好还有那个字段

**现象**：采集时 `collection_truncated` 既写进 observation 的 payload、也写进 observation 行的数据库列；
但 reconcile 关联完整性时用的是 **payload** 里的字段。旧版台账、手工造的行、或只写了列没写 payload 的记录，
完整性就**无法可靠恢复**。

**要求**：reconcile 判完整性时**以数据库列为准**（列是唯一真值），payload 只作辅助；
并保证"列里有、payload 没有"时仍能正确判定。
加测试：构造"列里有 truncated 标记、payload 里没有"的记录，断言判定仍正确。

---

## 交付物

1. 六项全部修复，每项配测试；`uv run pytest` 真实输出全绿（贴出来）。
2. `docs/m1-slice1.md` 补一段说明 G1 的 slot 级完整性判定规则（含判 `missed` 与判 `unknown` 的确切条件），
   以及 G2 的失败计数如何呈现。
3. `docs/decisions/0005-*.md` 一条决策记录：**完整性判定的粒度与证据来源**
   （slot 级覆盖 + 数据库列为准 + 解析失败必须可见），含被否方案与理由。
4. 新分支 `orca-ops-dev/m1-automation-a01-readonly-fix3`，**不改写 `fb2c7bd` 与 `514116a`**，不合并 main。
5. 提交前确认：`git diff --check` 干净、`docs/baseline/` 未改动（附件 blob 哈希仍 `cfe795f9c5b49991`）、
   `49c7322` 未被改写。

## 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。
报告写：六项各自「改了什么 / 测试断言 / 真实测试输出」，以及你**没有**改但认为该改的（写进待办，不要擅自扩大范围）。
卡住就写清卡在哪一步、需要什么才能继续，**不要跳过**。
