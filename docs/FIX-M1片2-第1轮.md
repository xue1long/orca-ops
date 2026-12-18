# 修复任务书：M1 片 2 第 1 轮（2 项收口阻塞 + 1 项方法论补齐）

**基线提交**：`d5cb212`（分支 `orca-ops-dev/m1-slice2-a02-a04`）
**工作区**：`C:/Users/HP/orca/workspaces/orca-ops/goosefish`
**来源**：片 2 独立复审（完整报告已归档到 `C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\REVIEW-片2复审-d5cb212.md`）
+ 秘书办独立复现（两项**均成立**）

> 本轮另含一条**秘书办自己的方法论漏洞**（L4），一并修。

---

## L1（阻塞）A02 的 CLI 集成口径错误：正常 fired 记录被漏掉

**复审结论**：`evaluator.py` 的 A02 口径**本身是对的**（只选 `status=fired`，
以 `startedAt`/`dispatchedAt`/`launchedAt` 判分子，缺启动证据的 fired 仍留在分母）。
但 `cli.py` 的 `item = {**occurrence, **run}` 会让**关联 run 的 `status=completed` 覆盖
occurrence 归一化后的 `status=fired`** → A02 的筛选条件一个都匹配不上。

**秘书办独立复现（CLI 级）**：临时台账里插一条 `fired` occurrence（`evidence_ref=run:r1`）
与一条 `completed` run（带 `startedAt`），跑 `orca-ops evaluate --metric A02`：
```
输出： n=null  d=0  status=N/A
期望： n=1     d=1
```
**同时暴露了秘书办上一轮的验证方法漏洞**：我当时直接调用库函数 `evaluate("A02", rows, ...)` 验口径，
**没有走 CLI 路径**，所以漏掉了这个缺陷（见 L4）。

**要求**：
- **归一化状态属于 occurrence，run 的原始状态属于另一个命名空间**，二者**不得互相覆盖**。
  实现形态你定（例如 run 字段统一加前缀、或整体收进 `item["run"]` 子对象），
  但 A02/A04 的 evaluator 必须能看到 occurrence 的 `status=fired`。
- **不得**用"哪个字典后合并谁"来碰运气；字段冲突要有明确规则并写进 ADR。
- 加**CLI 层**回归测试：真实 SQLite 台账（一条 fired occurrence + 一条 completed run）→
  走 `main(["evaluate", "--metric", "A02", ...])` → 断言 `n=1 d=1`。
  **测试必须走 CLI，不得只测库函数。**
- 同样补一条 A04 的 CLI 层用例（谓词 PASS 的到期项 → 计入分子）。

## L2（阻塞）散文断言 lint 可被绕过，且没有自动自证

**复审结论**：
- 当前 lint 只识别"赋值右侧为直接 `.read_text()` 调用、且源码片段含 `docs`"的变量。
  复审员实测以下**三种绕过全部未被拦住**：`Path(...).open().read()`、把 `read_text` 包进 list、
  把文档变量传给形参名不同的 helper 后在 helper 内断言散文。
- lint **自身没有自动自证**：没有"自动注入一条坏断言 → 确认 lint 会失败"的常规用例。

**秘书办裁定（照此实现）**：

> **1. 检测面要覆盖所有读取方式。** 只要一个测试函数（含它在同文件内调用的 helper）
> 读取了 `.md` 文件，该函数/Helper 内的 assert 若含**含空白或非 ASCII 的字符串字面量**
> （即散文形态），即判违规。标识符形态的字面量（`pages_fetched`、`PRIVATE_BODY_SENTINEL`）**允许**。
> **2. 必须有自动自证。** lint 用例自己构造违规样例（临时文件或 AST 片段喂给检测函数），
> 断言检测函数会把它判为违规；再构造合法样例，断言**不误伤**。
> **自证不得依赖人工改源码**（这正是验收 2/3 的原话）。
> **3. 兜底降级方案（若 1 的实现代价过高）**：**测试里禁止读取 `.md` 文件**——
> 需要被机器检查的文档内容改写成**机器可读声明文件**（TOML/JSON），测试断言那个文件；
> 散文本身不再被任何测试断言。这一方案同样满足验收 1/2/3，选它要在报告里写明理由。

## L3（中）A02 的 `inclusion_rule` 表述有缺口

复审结论：实现与 `missing_rule` 都把"缺启动证据的 fired"留在 A02 分母，
但 `config/metrics.toml` 的 A02 `inclusion_rule` 只写了 `status=fired`，**没有明写这一点**。
要求：补写清楚，保证该字段**单独阅读**也能明白分母纳排规则（基线 §6 要求指标定义可独立理解）。

## L4（秘书办的方法论漏洞，纳入本轮）

**要求**：A01 / A02 / A04 三条指标**各补一条走 CLI 的口径用例**（真实台账 → CLI 调用 → 断言 n/d/status），
不只测库函数。
并把这条写进 `docs/m1-slice2.md` 与 ADR：**口径类断言必须覆盖用户实际运行的路径**——
库函数与 CLI 是两条不同的路径，前者正确不代表后者正确。

## 附：复审员确认无异议的部分（不要重复改）

A04 主路径分母/谓词口径符合裁定；配置 method 与字段封闭且 evaluate 在开可写台账前加载配置；
A04 的 NOT_RUN / BLOCKED 显式出现且不进分子；Unicode Cc/Cf 拒绝、左闭右开端点、外部文本边界、
各 allowlist 的未知子键丢弃 —— 均已由复审员输入变异确认。

---

## 交付物

1. L1–L4 全部完成，各配测试；`uv run pytest` 真实输出全绿（贴出来）。
2. `docs/m1-slice2.md` 补：字段冲突规则、lint 的检测面与自证方式、CLI 层用例清单。
3. `docs/decisions/0009-*.md`（或修订既有 0009）：字段命名空间与冲突规则、lint 检测面与自证、口径断言须覆盖 CLI 路径。
4. 分支：继续在 `orca-ops-dev/m1-slice2-a02-a04` 上提交即可（**不改写既有提交**，不合并 main）。
5. 提交前确认：`git diff --check` 干净、`docs/baseline/` 未改动（附件 blob 哈希仍 `cfe795f9c5b49991`）、
   `49c7322` 未被改写、**工作区无未提交修改**。

## 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。
**完整报告写到 `docs/reviews/slice2-round1.md`**（工作区内，不提交）。
报告写：四项各自「改了什么 / 测试断言 / 真实测试输出」，以及未改但认为该改的。
卡住就写清卡在哪一步、需要什么才能继续，**不要跳过**。
