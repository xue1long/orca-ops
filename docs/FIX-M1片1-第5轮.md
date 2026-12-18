# 修复任务书：M1 片 1 第 5 轮（4 项收口阻塞）

**基线提交**：`e7d78ac`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix4`）
**工作区**：`C:/Users/HP/orca/workspaces/orca-ops/goosefish`
**来源**：末次复审（完整报告见 `C:\Users\HP\AppData\Roaming\orca\..\..\..\..\AppData\Local\Temp\orca-ops-last-review\docs\reviews\last-review.md`，
已归档到 `C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\REVIEW-末次复审-e7d78ac.md`）
+ 秘书办逐条独立复现（四项**全部成立**）

> 收口标准不变：① 复审无「必须修正」项　② pytest 全绿　③ 秘书办反例通过。
> **本轮含一条需要你实现的口径裁定（I3），裁定已给定，照做即可。**
> 仍只做 A01/DQ01，不扩大范围。

---

## I1（阻塞）配置校验不完整：`grace_minutes` 可在开库后失败并回显其值

**复审结论**：`load_plans` 只要求 `grace_minutes` 存在，**不校验类型/范围**；
`reconcile` 先 `init_db`，之后才在 `build_expected_occurrences` 里执行 `int(plan.get("grace_minutes", 0))`。

**秘书办独立复现**（注入 `grace_minutes = "nope"`）：
```
stderr: orca-ops: invalid literal for int() with base 10: 'nope'
exit 2，且 ledger.sqlite 被创建 ❌
```
即：既回显了配置值，又违反了 H2「语义校验先于可写 DB、错误不含配置值」。

**要求**：
- **配置里每一个字段都要做类型与范围校验**，不只时区与 rrule。至少覆盖
  `grace_minutes`（非负整数、有上限）、`schedule_revision`、`automation_id`、
  `acceptance_predicate_ref`、rrule 的各组成部分、时区。
- **所有**配置校验必须在**打开可写数据库之前**完成。
- 配置错误消息**不得回显任何配置值**（包括 `'nope'` 这类字面量），只说字段名与约束，
  例如：`orca-ops: plans.toml: grace_minutes must be a non-negative integer`。
- 加测试：**逐字段**注入非法值（至少 grace_minutes 的类型、负数、超大值，以及时区、rrule、标识字段），
  断言统一为：退出码非 0、无 traceback、无配置值回显、**未创建任何台账文件**。

## I2（阻塞）无效/缺字段的 Orca 集合响应被静默当作"完整的空采集"

**复审结论**：`collect_runs` 用 `payload.get("runs", [])`、`collect_automations` 用
`payload.get("automations", payload.get("items", []))`。响应缺字段时**不报错**，
返回"0 条记录、truncated=False、pages=1"——即**把"没采到"当成"完整采过但没有 run"**，
上层会把过期槽位误判成 `missed`。

**秘书办独立复现**（把适配器响应固定为 `(0, {})`）：
```
collect_runs        -> 无异常，records=[]
collect_automations -> 无异常，records=[]
```

**要求**：
- **"确实没有记录"与"响应形状不对/采集失败"必须可区分**。
  响应缺 `runs`/`automations` 键、或结构不是预期的 list 时，**必须抛错**，
  不得降级成空结果。
- 失败不得被上层当作"完整采集"：该次采集对应的槽位应判 `unknown`，且失败必须**可见**
  （计数 / 报告 / doctor），与 G2 的解析失败同一套可见性机制。
- 采集命令整体失败（退出码非 0）时同样不得产出"空但完整"的结果。
- 加测试：把响应固定为 `{}`、`{"runs": "not-a-list"}`、`{"automations": {}}` 三种，
  断言**均报错**，且上层不会把相关槽位判成 `missed`。

## I3（阻塞 · 秘书办口径裁定）逐槽完整性的判定规则必须改为"存在完整采集即可判 missed"

**问题**：当前实现对每个 slot 取所有 `observed_at >= grace_until` 的候选观测里**最新**的一条作为依据
（`reconciler.py` 的 `basis = max(candidates, key=observed_at)`），若这条被截断就判 `unknown`。
后果：**较新的截断观测会盖掉较早的完整观测**，于是复审要求的混合语义
（同一 automation：旧完整采集让早 slot 判 `missed`、新截断采集让后 slot 判 `unknown`）
**在当前规则下根本产生不出来**，测试也就无法证明。

**秘书办裁定（照此实现）**：

> 对 slot S（宽限边界 G），候选观测 = 同一 automation 且 `observed_at >= G` 的观测。
> - **候选为空** → `unknown`（从未在其宽限期之后采集过，不能断言它没发生）
> - **候选中存在至少一条未被截断的观测** → `missed`（一次完整采集足以证明该次运行不存在）
> - **候选全部被截断** → `unknown`（截断的采集永远不能证明任何事）
>
> 依据：基线 §1.2 第 2 条（不伪造证据）与 §3.3 第 4 条（未采集到不是未发生）。
> 一句话：**只有"完整的采集"才能证明"没发生"；截断的采集永远不能。**

**要求**：
- 实现改为上述规则（判据从"最新一条"改为"是否存在完整的一条"）。
- 报告里逐槽给出的**判定依据**要相应调整：现在应能表达
  "早 slot 依据 09:06 的完整采集判 missed"、"后 slot 依据 10:06 的截断采集判 unknown"。
- **必须新增测试覆盖复审要求的混合场景**：**同一个 automation**，
  一次旧完整观测 + 一次新截断观测 + 落在两个时段的 slot，断言
  早 slot = `missed`（依据旧完整观测）、后 slot = `unknown`（依据新截断观测）。
  （现有那个"mixed"用例实际用的是**两个不同 automation** a1/a2，**不算**覆盖，请重写。）
- 同时保留"无候选观测 → `unknown`"的用例。
- 迟到记录的既有修订路径（§3.3 第 5 条：迟到记录重算受影响窗口并保留旧结果与修订原因）
  在新规则下要仍然成立：某 slot 曾判 `missed`，之后来了完整采集且发现该运行，
  应重算为 `fired` 并保留修订原因。请一并验证。
- 写一条 ADR（0007）记录本裁定：判据、依据、被否方案（"取最新观测"）与理由。

## I4（阻塞）H4 要求的测试形态未达成，散文依赖断言仍有 6 处

**复审结论**（秘书办已 grep 确认，行号如下）：
```
201: assert "Slot completeness evidence" in render(...)
231: assert "Observation parse failures" in report["markdown"]
342: assert "Excluded: 1" in render(...)
360: assert ("超集" in doc or "superset" in doc) and ("结构字段" in doc or "structural fields" in doc)
366: assert ("不改台账" in doc or "does not modify the ledger" in doc) and "__pycache__/" in doc
390: assert "pages_fetched" in doc and ("数据可能不完整" in doc or "data may be incomplete" in doc)
```
H4 要求的是：**G1/G2 的主要断言落在 JSON model 上，Markdown 侧只留一处集成检查，
且不存在其他依赖散文措辞的语义断言**。当前不成立。

**要求**：
- 把 201/231/342 的语义断言迁到 **JSON report model** 上（逐槽 basis、解析失败计数与 ID 列表、
  排除项数量与条目）。
- 360/366/390 这三处**文档散文断言**：语义上要保证的东西（model 只多结构字段、doctor 不改台账、
  采集可能不完整需显式提示）应当由**行为断言**覆盖，而不是靠文档里出现某句话。
  若确实需要保留文档检查，只允许**一处**纯存在性检查（如文档提到 pages_fetched 这个字段名），
  其余改成行为断言。
- Markdown 侧**保留一处**集成性检查即可（确认报告确实渲染出证据段）。
- 顺带排查是否还有别的散文依赖断言，一并清掉。

---

## 交付物

1. I1–I4 全部完成，每项配测试；`uv run pytest` 真实输出全绿（贴出来）。
2. `docs/m1-slice1.md` 补：逐槽完整性判据的新规则、配置字段校验清单、采集失败与空结果的区分。
3. `docs/decisions/0007-slot-completeness-rule.md`：记录 I3 的口径裁定（判据、依据、被否方案）。
   若 I1/I2/I4 需要单独决策，可合并到 0006（配置校验前移与错误规范化）。
4. 新分支 `orca-ops-dev/m1-automation-a01-readonly-fix5`，**不改写 `e7d78ac` 及更早的提交**，不合并 main。
5. 提交前确认：`git diff --check` 干净、`docs/baseline/` 未改动（附件 blob 哈希仍 `cfe795f9c5b49991`）、
   `49c7322` 未被改写、**工作区无未提交修改**。

## 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。
**完整报告写到 `docs/reviews/round5.md`**（工作区内，不提交）。
报告写：四项各自「改了什么 / 测试断言 / 真实测试输出」，以及未改但认为该改的（写进待办）。
卡住就写清卡在哪一步、需要什么才能继续，**不要跳过**。
