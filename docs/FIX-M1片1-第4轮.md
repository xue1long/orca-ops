# 修复任务书：M1 片 1 第 4 轮（2 项收口阻塞 + 3 项补充）

**基线提交**：`fc4fbb5`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix3`）
**工作区**：`C:/Users/HP/orca/workspaces/orca-ops/goosefish`
**来源**：M1 片 1 收口复审（完整报告见 `C:\Users\HP\AppData\Local\Temp\orca-ops-final-review\docs\reviews\final-review.md`）
+ 秘书办逐条独立复现（两项阻塞**均已复现成立**，其中 H2 的泄漏范围比报告描述更大）

> 收口标准不变：① 复审无「必须修正」项　② pytest 全绿　③ 秘书办反例通过。
> 本轮修完即再走一次收口复审；仍只做 A01/DQ01，不扩大范围。

---

## H1（阻塞）默认/无证据路径仍把「缺数据」判成 `missed`

**复审结论**：`build_expected_occurrences` 的 `collection_complete` 默认值仍是 `True`
（`src/orca_ops/ops/reconciler.py:54`）；只有调用方传入 `collection_observations` 时才走按 slot 的证据分支。
用仓库计划与过期窗口直接调用、**不传** `collection_observations`，实测结果为 `[('missed', None)]`。
后果：函数 API 的缺省路径、以及任何漏传参数的调用方，都会得到"本应发生而未发生"的错误断言，
而这条 automation 级旧开关**可以绕过** slot 级证据判定。

**秘书办独立复现**（干净副本，Python 直接调用）：
```
build_expected_occurrences(plans, window, None, as_of=...) -> [('missed', None), ('missed', None), ('missed', None)]
```

**要求**：
- **默认路径必须是保守的**：拿不到任何逐槽观测证据时，slot 只能是 `unknown`，**不得**是 `missed`。
  唯一能产生 `missed` 的条件是**存在该 slot 到期之后的、且未被截断的采集观测**。
- 旧的 automation 级 `collection_complete` 开关**不得**成为绕过 slot 级证据的后门：
  要么删除，要么降级为"仅当该 automation 有逐槽证据时才生效"的辅助参数。
  秘书办倾向**删除**该开关（它的存在就是为了绕过证据），但若你判断保留更安全，
  必须在 ADR 里写明它**不能**把无证据 slot 变成 `missed`。
- CLI 主路径（会传观测列表）行为**必须不变**：`unknown`/`missed` 的判定结果与现在一致。
- 加测试：①不传 `collection_observations` → 全部 `unknown`；②传观测列表 → 现有行为不变。

## H2（阻塞）无效时区配置 → 完整 traceback 泄漏自由文本与绝对路径，且失败仍留下台账

**复审结论**：`load_plans` 只校验必需键存在；真正的时区校验延迟到 `ZoneInfo(plan["timezone"])`
（`src/orca_ops/ops/reconciler.py:25`），而该异常类型未被 CLI 的异常处理覆盖（`cli.py:237`），
于是打印**完整 traceback**，并且**台账已被创建**。

**秘书办独立复现**（干净副本，注入 `timezone = "PRIVATE_TIMEZONE_SENTINEL"`），
实际输出比报告描述更严重 —— traceback 里同时出现：
- 配置里的自由文本原值：`'No time zone found with key PRIVATE_TIMEZONE_SENTINEL'`
- **绝对路径**：本仓库源码路径（`...\src\orca_ops\ops\reconciler.py`）
  **以及 Python 安装路径**（`C:\Users\HP\AppData\Roaming\uv\python\cpython-3.12-windows-x86_64-none\Lib\zoneinfo\_common.py`）
- 且命令失败后，**`ledger.sqlite` 仍被创建**（28672 字节）

这同时违反 ADR 0004 自己承诺的三条：配置先校验、错误不泄漏自由文本与路径、失败不留台账。

**要求**：
1. **配置语义校验前移**：在**打开可写数据库之前**完成配置校验，至少包括
   时区可解析（`ZoneInfo` 能取到）、rrule 受支持、必需字段齐备、标识字段格式合规（见 H5）。
   校验失败 → **不得创建任何台账文件**。
2. **配置错误规范化**：配置类错误必须被 CLI 的异常处理捕获，输出**一行**可读消息，
   **不含**：配置里的自由文本原值（时区名、rrule）、**任何绝对路径**（含源码路径与 Python 安装路径）。
   允许包含：字段名、文件名/目录名、允许的取值集合说明。
3. **兜住异常类型**：当前 `main` 只捕获特定异常类型，导致 `ZoneInfoNotFoundError` 之类漏出 traceback。
   请把"配置/解析类异常"统一归一化（不要靠逐个类型枚举），确保**任何**异常都不会打印 traceback。
   同时确认：异常路径下 stdout/stderr 都不含上述敏感内容。
4. 加测试：注入坏时区与坏 rrule 各一条，断言
   ①退出码非 0　②输出**无 traceback**　③输出**不含**注入的字符串　④输出**不含绝对路径**
   ⑤**未创建任何台账文件**。

## H3（补充）G1 测试没覆盖要求的混合场景与缺省路径

复审指出 `test_g1_completeness_is_selected_per_slot_and_reports_basis` 两个 slot 都断言 `unknown`，
没有覆盖「旧完整采集 + 新截断采集 → **不同 slot 得到不同结论**」的混合情形，
也没覆盖 `collection_observations=None` 的缺省路径。

**要求**：补上这两个用例，断言要具体（哪个 slot 依据哪次观测、结论是什么），
不要只断言"数量对"。

## H4（补充）G1/G2 的新测试仍在断言散文措辞（脆断言，已连续咬我们两次）

G1 断言 Markdown 的 `Slot completeness evidence` 标题、G2 断言 `Observation parse failures: 1` 这段渲染文本。
这类断言会因正常改写措辞而假失败。

**要求**：把主要断言挪到 **JSON model** 上（逐 slot 的 basis、解析失败计数、关联 automation ID），
Markdown 侧**保留一处**集成性检查即可。
顺带排查本仓库还有没有别的散文措辞断言，一并改掉。

## H5（补充）计划配置里的标识字段没有格式与长度约束

`automation_id` 等值随后会进数据库记录与报告；当前只校验"键存在"，
误填的自由文本会被写进台账与报告。

**要求**：给标识/ref 类字段定义**受限格式与长度**（例如 UUID 或受限字符集 + 长度上限），
不合法即按 H2 的配置错误路径处理（不建台账、不泄漏原值）。

---

## 交付物

1. H1–H5 全部完成，每项配测试；`uv run pytest` 真实输出全绿（贴出来）。
2. `docs/m1-slice1.md` 补：默认路径的保守口径、配置校验前置的时机与错误消息规则。
3. `docs/decisions/` 补一条决策记录（0006）：**配置校验前移与错误规范化**
   （含 H1 的默认口径裁定、H5 的标识字段约束、被否方案与理由）。
4. 新分支 `orca-ops-dev/m1-automation-a01-readonly-fix4`，**不改写 `fc4fbb5` 及更早的提交**，不合并 main。
5. 提交前确认：`git diff --check` 干净、`docs/baseline/` 未改动（附件 blob 哈希仍 `cfe795f9c5b49991`）、
   `49c7322` 未被改写、**工作区无未提交修改**（上一轮 worker 声称完成却没提交，本轮务必提交到位）。

## 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。
**并把完整报告写到 `docs/reviews/round4.md`**（工作区内，不要提交）——Orca 会截断长消息。
报告写：五项各自「改了什么 / 测试断言 / 真实测试输出」，以及未改但认为该改的（写进待办）。
卡住就写清卡在哪一步、需要什么才能继续，**不要跳过**。
