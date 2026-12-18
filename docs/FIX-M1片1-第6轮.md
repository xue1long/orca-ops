# 修复任务书：M1 片 1 第 6 轮（2 项收口阻塞 + 2 项裁定）

**基线提交**：`c0f9b6d`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix5`，已并入 main 的任务书与决策记录历史）
**工作区**：`C:/Users/HP/orca/workspaces/orca-ops/goosefish`
**来源**：第 2 次收口复审（完整报告已归档到 `C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\REVIEW-收口复审2-5789f2f.md`）
+ 秘书办逐条独立复现（两项阻塞**均已复现成立**）

> 收口标准不变：① 复审无「必须修正」项　② pytest 全绿　③ 秘书办反例通过。
> 本轮含两条秘书办裁定（J2 的副作用边界、J3 的校验范围），照做即可。仍只做 A01/DQ01。

---

## J1（阻塞）那个专门拦 stderr 回显的守卫本身是坏的

**复审结论**：`test_h2_every_plan_field_is_validated_before_ledger` 第 289 行：

```python
output = capsys.readouterr().out + capsys.readouterr().err
```

第一次 `readouterr()` **已经把捕获缓冲清空**并返回 (out, err)，第二次调用返回的是**空字符串**。
于是 `output` = stdout + **空 stderr** —— 这条用例**从来没有真正检查过 stderr**。
复审员把 `grace_minutes` 的错误消息临时改成回显实际值，该测试组仍然 **17 passed**，证明守卫无效。

**秘书办独立复现**（pytest 内探针）：
```
first.err='STDERR-MARK\n'   second.err=''
```
即：第一次读取拿到 stderr，第二次读取拿到空。

**要求**：
- **一次 `readouterr()` 取 (out, err) 一起用**（例如 `captured = capsys.readouterr()`，
  然后分别用 `captured.out` 与 `captured.err`）。**全仓库**排查还有没有第二处同样的
  `readouterr().out + readouterr().err` 写法，一并修掉。
- 修好之后，**每个配置字段**的用例都要真正断言：stderr 里**既没有该字段的注入值**
  （如 `'nope'`、`999`、`-1`、`PRIVATE`），**也没有 `Traceback`**，且 stdout 同样干净。
- **给这道守卫做自证**：在测试文件里加一条（或在现有用例里加注释说明）说明
  "把错误消息改成回显值，本用例会失败"。复审员会再做一次变异来验证，所以这条必须**真的成立**。
- 自证方式建议：加一个测试，构造一个**故意回显注入值**的错误消息路径，断言当前守卫能抓到它
  （即用一个假的"会回显的实现"证明守卫不瞎）。这是防止守卫再次被悄悄改坏的护栏。

## J2（阻塞 · 秘书办裁定）Automation 列表层采集失败没有落失败记录，doctor/report 里也没有它

**复审结论**：`cli.py` 的 collect 分支里 `projected = collect_automations()` **没有被 try 包住**；
run 子采集失败会被转成 `collection_failed=true` + `collection_truncated=true` 并落库，
但**列表层失败**直接抛出，**不落任何失败行**，因此 `doctor` / report 里没有这次失败的计数或状态。
当前可见性只限"执行 collect 时的 CLI 报错"。

**秘书办裁定（照做）**：

> **配置错误** = 我们还没开始工作 → **零副作用**，不建台账（保持 I1 的保证不变）。
> **采集失败**（列表层或 run 层）= 我们已经开始工作了 → **必须留下可核验的失败记录**，
> 并进入 doctor 与报告的计数；**允许**为此创建台账（记录"我们试过且失败了"本身就是要留痕的）。
>
> 两者边界清晰，不得互相破坏：配置错误仍然**不得**创建台账。

**要求**：
- 列表层采集失败要被转成与 run 层**同一套**失败记录机制（`collection_failed` + 失败计数 +
  受影响的 automation ID），并出现在：collect 的输出、`doctor --json` 的失败计数、report 的失败段。
- 该次失败之后，受影响 automation 的槽位必须**保持 `unknown`**（不得因为"没有新观测"而被判 `missed`）。
- 不得为此破坏"配置错误零副作用"的保证：加测试同时钉住两边
  （配置错误 → 不建台账；采集失败 → 有失败记录可见）。
- 加测试：让 `collect_automations` 失败，断言 ①失败计数在 doctor 与 report 里可见
  ②相关槽位是 `unknown` 而非 `missed` ③台账里存在该失败记录。

## J3（秘书办裁定）配置校验要覆盖 `metrics.toml` 的自由文本字段

**复审员标 UNVERIFIED 并请示范围**：`load_metrics` 目前只检查定义对象与
`formula / version / window / missing_rule` 的存在性，**不逐字段做类型/范围校验**；
而 `metrics.toml` 里 `threshold`、`owner`、`definition`、`source_fields`、`evidence_index`、
`inclusion_rule`、`window`、`timezone` 都是**自由文本**，其中 `threshold`/`owner` 还会被渲染进报告。

**秘书办裁定：要覆盖。** 理由与 I1 同源——这些值同样会进入台账与报告，是同一个自由文本注入面。

**要求**：
- `load_metrics` 对上述每个字段做类型与约束校验：**长度上限** + **字符集限制**（拒绝控制字符）
  + 类型约束（数值字段必须是数值）。
- 错误消息**不回显原值**，只说字段名与约束。
- 校验必须在**打开可写数据库之前**完成（与 I1 一致）。
- 加测试：逐字段注入超长 / 含控制字符 / 类型错误的值，断言退出码非 0、无回显、无 traceback、未建台账。

## J4（复审员指出的未覆盖项）列表层失败之后接续 reconcile，槽位状态要有明确行为并被测试

**复审结论**：列表层失败后程序不写失败证据，随后 reconcile 仍使用台账中**已有的完整候选观测**；
仓库未测试这条链路。

**秘书办裁定**：**已有观测仍是有效证据**——旧观测采到过的时间段，其"没发生"结论继续成立。
但必须有两条：
1. 该次失败**必须可见**（J2 已要求）；
2. 行为要**写进文档与 ADR**，并有测试钉住（列表层失败 → 后续 reconcile 仍按旧观测判定，
   且失败状态在报告里可见）。

**要求**：写一条 ADR（0008）记录 J2 的副作用边界裁定与 J4 的行为约定；
加测试覆盖"列表层失败 → reconcile → 槽位状态与失败可见性"这条链路。

---

## 交付物

1. J1–J4 全部完成，每项配测试；`uv run pytest` 真实输出全绿（贴出来）。
2. `docs/m1-slice1.md` 补：配置校验的**完整字段清单**（plan + metrics 两份）、
   采集失败与配置错误的副作用边界、列表层失败后的续接行为。
3. `docs/decisions/0008-collection-failure-visibility.md`：J2 副作用边界 + J4 行为约定。
4. 分支 `orca-ops-dev/m1-automation-a01-readonly-fix6`（从当前 `fix5` 切出即可，已含全部历史），
   **不改写既有提交**，不合并 main。
5. 提交前确认：`git diff --check` 干净、`docs/baseline/` 未改动（附件 blob 哈希仍 `cfe795f9c5b49991`）、
   `49c7322` 未被改写、**工作区无未提交修改**（`docs/reviews/` 按要求不提交）。

## 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。
**完整报告写到 `docs/reviews/round6.md`**（工作区内，不提交）。
报告写：四项各自「改了什么 / 测试断言 / 真实测试输出」，以及未改但认为该改的（写进待办）。
卡住就写清卡在哪一步、需要什么才能继续，**不要跳过**。
