# 修复任务书：M1 片 1 第 7 轮（1 项收口阻塞）

**基线提交**：`abd0a13`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix6`）
**工作区**：`C:/Users/HP/orca/workspaces/orca-ops/goosefish`
**来源**：第 3 次收口复审（完整报告已归档到 `C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\REVIEW-收口复审3-abd0a13.md`）
+ 秘书办独立复现（**成立**）

---

## K1（阻塞）run 层采集失败会覆盖同 automation 先前的完整观测

**复审结论**：cli.py 的 runs 异常分支把失败标记写回 automation 列表对象，其 `source_id` 是 automation ID；
`storage.py` 对该主键冲突执行 `ON CONFLICT(source_id) DO UPDATE`。
于是**一次失败采集会把先前的完整观测顶掉**，该 automation 的完整证据就此消失，
其槽位再也判不了 `missed`（只能 `unknown`）——违反 ADR 0008「已有观测仍是有效证据」的决策。

**秘书办独立复现**（预置 source_id="a1" 的完整观测，再让 runs 抛错）：
```
预置： source_id=a1  observed_at=2020-01-01T09:06:00Z  truncated列=0  payload含失败标记=False
采集后：source_id=a1  observed_at=2020-01-01T10:00:00Z  truncated列=1  payload含失败标记=True
台账观测行数：1（预置 1 条）
=> 完整观测被失败记录覆盖：是 ❌
```
注意：**列表层**失败走的是 `source_id = f"collection-failure:{automation_id}:{failed_at}"`（含时间戳，不覆盖），
所以那一条路径是对的；**run 层**这条路径是错的。两者要统一。

**基线依据**：正文 §3.3 第 3 条「原始事实**不静默覆盖**」；ADR 0008。

### 秘书办裁定（照此实现；实现形态你定，语义必须满足）

> **1. 采集尝试记录是追加式的。** 每一次采集尝试（成功或失败）都留下一条记录，含
> `automation_id`、`observed_at`、是否完整、是否截断、是否失败。**任何一次后续尝试都不得覆盖或删除先前的记录。**
> **2. run 级观测保持幂等。** 同一个 run id 被反复采集**不得**产生重复记录（基线幂等要求）。
> **3. 逐槽判据必须能看到历史。** reconciler 判定某槽位 `missed` / `unknown` 时，
> 要用**该 automation 的全部历史采集尝试**（不只是最新一次）——
> 这正是 I3 裁定里「候选中存在至少一条未截断的观测即判 missed」能够成立的前提。
> **4. 「当前状态」视图 = 每个 automation 最新一次尝试**（doctor / report 用它展示当前采集状况）。
> **5. 保留策略**：采集尝试记录会累积。MVP 规模下可暂不清理，但要在
> `docs/m1-slice1.md` 写明「记录会增长、保留策略待定」，并指向基线 §3.3 第 7 条
> （保留期由用户批准）。不要自行实现删除或压缩。

实现形态二选一（语义等价即可）：
- **两张表**：`run_observations`（一行 = 一个 run，PK = run id，重采集幂等更新）
  与 `collection_attempts`（一行 = 一次采集尝试，追加式，含来源与失败信息）；reconciler 从后者取候选证据。
- **一张表 + 复合主键**：主键含身份与尝试序号，并区分 run 级身份与采集尝试身份。

**必须覆盖的回归测试**（这是本项的核心断言）：
> **同一 automation**：先有一次**完整**采集，随后有一次**失败**采集 →
> ①先前的完整观测**仍在台账里**（未被覆盖）；②该 automation 的槽位在有完整证据时仍判 **`missed`**（不是 `unknown`）；
> ③失败本身**依然可见**（doctor / report 的失败计数与 ID 列表照旧）。
> 另加：同一 run 被采集两次 → **不产生重复 run 观测**（幂等）。

### 附带修一处（复审员标 UNVERIFIED，我裁定要修）

`minimum_sample` 只校验了类型与 `>= 1`，**TOML 的 `inf` / `nan` 会被接受**
（实测 `minimum_sample=inf` 被 `load_metrics` 接受，随后 evaluate 报通用 `operation failed`）。
要求：`minimum_sample` 必须是**有限**数值（拒绝 `inf` / `nan`），错误消息不回显原值，并加测试。

---

## 复审员列出的片 2 待办（本轮**不做**，但请确认理解一致，并写进 `docs/m1-slice1.md` 的待办段）

1. `minimum_sample` 的 inf/nan 校验（**本轮已并入上面，一并做**）
2. "printable" 正则排除 ASCII 控制符，但**未覆盖 bidi / 零宽等 Unicode 格式符** → 片 2 明确字符口径并加样例
3. **F12 缺 end 边界样例**：闭区间变异仍通过（`instant == end` 是否应被排除没有用例钉住）
4. allowlist 只限制**字段名**；automation `name`、run `workspaceDisplayName` 等**外部自由文本**无字符/长度校验
   即存入 observation JSON → 片 2 决定保留策略并加输入边界测试
5. allowlist **逐子对象穷举**的变异检验尚未做（复审员标 UNVERIFIED）

---

## 交付物

1. K1 + `minimum_sample` 两项完成，各配测试；`uv run pytest` 真实输出全绿（贴出来）。
2. `docs/m1-slice1.md` 补：采集尝试记录与 run 观测的区分、历史保留说明（记录会增长、保留策略待定）、
   以及上面五条片 2 待办。
3. ADR 0008 **补充或修订**：写明"采集尝试记录追加式、run 观测幂等"这条决策的实现形态与理由
   （若沿用 0008 修订它，不要新开编号造成 ADR 编号漂移）。
4. 分支 `orca-ops-dev/m1-automation-a01-readonly-fix7`（从当前 `fix6` 切出，已含全部历史），
   **不改写既有提交**，不合并 main。
5. 提交前确认：`git diff --check` 干净、`docs/baseline/` 未改动（附件 blob 哈希仍 `cfe795f9c5b49991`）、
   `49c7322` 未被改写、**工作区无未提交修改**（`docs/reviews/` 按要求不提交）。

## 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。
**完整报告写到 `docs/reviews/round7.md`**（工作区内，不提交）。
报告写：两项各自「改了什么 / 测试断言 / 真实测试输出」，以及未改但认为该改的（写进待办）。
卡住就写清卡在哪一步、需要什么才能继续，**不要跳过**。
