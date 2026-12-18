# ORCA-OPS-ARCH-001 V1.3.1 自我运营与进化体系架构基线（MVP 正文）

| 文档控制 | 内容 |
|---|---|
| 编号 / 版本 | ORCA-OPS-ARCH-001 V1.3.1（用户签认版，2026-12-18） |
| 状态 | 已由用户签认（2026-12-18，对话确认）· MVP 正文；未冻结；不授权开发、安装或生产变更（开工须另行批准） |
| 基线来源 | ORCA-OPS-ARCH-001 V1.3（552 行）与工作区既有包 `orca-v13-architecture/`（`ARCHITECTURE.md` 735 行）逐项合并；两份原文保留不动；对照与裁决见附件 C |
| 日期 | 2026-12-18 |
| 证据边界 | 外部版本、许可与接口为 2026-12-18 快照；本轮未重新访问仓库或本机，未安装插件、未运行代码；`[已核实]` 指输入报告已核实，`[待实测]` 指须现场验证，`[流程]` 指依赖人或流程执行的约束，`[机制]` 指由系统或 OS 真实强制执行的控制 |
| 判定原则 | 未实测不报通过；未观测不等于未发生；模板值、建议值与阈值均待用户确认为准 |

---

## 1. 定位与不变量

### 1.1 定位

Orca 原生执行与状态数据 + 少量运营治理内核 + 可选插件视图与遥测扩展。业务闭环：只读采集 → 预期触发对账 → 确定性指标与基线 → Signal → 人工确认 Issue → 人工修复 → 角色分离的独立验证 → 观察窗口 → 人工回滚或关闭。流程图为业务示意，不是状态机。

### 1.2 不变量（不可由配置放宽）

1. **Orca 唯一执行源**：Automation、Run、Task、Dispatch、Worker 与 Agent 状态以 Orca 为准；本体系只存引用，不建第二调度器，不复制第二份状态表。
2. **不伪造证据**：Agent 自报 `done`、Trace 存在、插件画布、活跃时间均不构成业务成功；未观测记为 unknown。
3. **单写入入口**：治理台账只有一个写入入口 `orca-ops` CLI，唯一写入身份是持有写权限的运维身份；Bot 只提建议与草案，不直接写台账。MVP 下 Bot 与运维同在当前用户上下文，此为 `[流程]` 约束，不作技术隔离声明。
4. **写入边界技术化之前**：不实现 `OrcaWriteGateway`，不提供自动派发开关，不开放自动修复；无法以独立 OS 账号/ACL 加负向用例证明隔离时，自动修复永不开放 `[机制]`。
5. **审批是记录不是闸门**：`ApprovalRef` 记录既成批准；MVP 不校验派发，不授予任何 OS 或 Orca 权限；缺失、过期或范围不符的批准不得作为执行依据 `[流程]`。
6. **独立验证是角色分离**：验证者不得是执行者且不得复用执行会话 `[流程]`；`VERIFIED_PASS` 须全部必检项通过并至少 1 条证据引用。
7. **观察窗口闭合**：Issue 未过观察窗口不得 `CLOSED`；窗口不足证据时保持 `OBSERVING` 并进入 Report，不以 `done` 或观察超期替代。
8. **失败隔离**：任何可选插件或外部后端的故障不得阻断 Orca 运行与核心只读计算。

### 1.3 权限与动作等级

| 等级 | 动作 | MVP 状态 |
|---|---|---|
| L0 Observe | 只读采集元数据、状态与文件元数据 | 开放，限已批准范围 |
| L1 Analyze | 诊断、报告、修复草案 | 开放，只写获准输出目录 |
| L2 Scoped Execute | 受控执行修复 | 不开放；仅人工批准、人工执行，前置见附件 A |
| L3 Human Controlled | 安全配置、权限、密钥、生产发布、不可逆变更 | 未授权；逐次人工审批，仍受底层权限约束 |

---

## 2. MVP 范围与非目标

### 2.1 范围

MVP = **M0 只读盘点 → M1 原生只读采集、对账与基础指标 → M2 回填、基线、Signal 与 Issue 人工确认 → M3 人工修复段**（人工批准 → 人工执行 → 独立验证 → 观察窗口 → 人工回滚/关闭）。全部治理写入为 `[流程]` 记录。阶段出口条件与 14 条用例见 §8。

### 2.2 非目标

不自研 Trace 引擎、Span 存储、工作流画布、Agent Board、LLM 评估平台、通用漂移算法、统一大屏；不新增常驻服务、队列、守护进程或第二审批系统；不强制安装任何插件；不要求 Opik、Evidently、OTel 导出、知识发布或自定义目标作为 MVP 依赖。上述内容均保留为附件 A 扩展规范，不删除。

### 2.3 技术边界

单仓单模块 + `orca-ops` CLI（Python 3.11+ 单栈）；存储候选为单个 SQLite 台账（单写入者、事务、唯一键）+ 版本化配置 + 证据引用文件；试点规模小可先用版本化结构化文件，二者择一作为真值，不长期双写。采集只用 Orca CLI、Host API、受控文件元数据；不读 Orca 内部数据库，不写 Orca 内部数据目录。回填规则、最小目录与运营调度约束见附件 A.8（回填与基线属 M2，其余为建议，不作为额外依赖）。全文除附件 B 外不出现插件版本号。

---

## 3. 四逻辑模块与数据所有权

### 3.1 模块（同一进程/仓库内的四个逻辑职责，共处一个轻量模块）

| 模块 | 输入 → 输出 | 包含子职责 | 不承担 |
|---|---|---|---|
| Read Adapter | Orca CLI/API/授权文件元数据 → 归一化观测事实、覆盖率、水位 | 读取、幂等、时间与时区归一 | 执行任务；读取内部库；推断缺失关系 |
| Metrics | 观测事实 + 指标与验收配置 → 指标结果、基线、Signal | `Reconciler`（应发生 occurrence 对账）、`Evaluator`（公式求值与阈值）、`Signal Intake`（归一化、去重键、候选） | 用 LLM 改数；通用漂移算法 |
| Governance Ledger | Signal/人工确认、批准、任务与验证引用 → Issue/Repair 记录 | 状态机守卫、追加日志、观察窗口 | 调度；复制审批系统 |
| Report | 指标与证据索引 → 只读 Markdown 摘要 | 汇总、下钻引用、新鲜度提示 | 独立业务真值；写回任何状态 |

### 3.2 数据所有权

| 对象 | 唯一权威来源 | 本体系持有 |
|---|---|---|
| Automation / Run / Task / Dispatch / Worker / Agent | Orca 原生对象 | 稳定 ID 引用、来源、观测时间、覆盖率 |
| Tool 调用 / Token | Orca Hook、会话文件、Provider 记录 | 只读元数据与引用；缺失即 unknown |
| 预期发生（Expected Occurrence） | `Metrics.Reconciler` 按版本化计划生成 | automation_id + schedule_revision + scheduled_at + expected_n |
| 结果与验收 | 现有 Brief / Spec / 任务验收条款 | 引用、版本、验收条件，不另写需求 |
| 指标定义与结果 | 版本化配置 / `Metrics` 确定性计算 | 口径、窗口、n/d、排除项、引擎版本、证据 |
| Signal / Issue / Repair | `Governance Ledger` | 业务记录与状态迁移 |
| 审批 | Orca Decision Gate 或具名用户授权 | `ApprovalRef` 记录与引用，非审批权威 |
| 验证 / 观察 / 回滚 | 独立验证记录、观察窗口记录 | 检查项、结论、证据引用、回滚引用 |
| 证据 | 原始文件 / 测试报告 / 日志 | 定位、SHA-256、权限级别、保留期；不复制正文 |

### 3.3 数据可靠性规则

1. 以来源稳定 ID 或可重放键做幂等；无法可靠区分时标弱关联，不猜身份；重放、重启、重复分页不重复计数。
2. UTC 存储，保留业务时区与计划版本；区分 scheduled_at、due_at、occurred_at、started_at、completed_at、observed_at。
3. 原始观测按版本保存或保存证据引用；规范化可重算且保留版本；原始事实不静默覆盖，回填与实时分别标注。
4. 记录缺页、水位、来源心跳、解析失败、拒绝访问、最后成功时间与过期数据；未采集到不是未发生。
5. 迟到记录重算受影响窗口并保留旧结果与修订原因；聚合层重复事件不当作重复任务。
6. 失败保存一致性；只读操作有限重试；写入结果不明先查询对账，非幂等操作禁止盲目重试。
7. 证据最小化、访问隔离与保留策略由用户批准；备份与恢复演练留记录；按授权清理的记录标为不可再重算。
8. 台账写入边界（`I-WRITE`）：唯一入口 `orca-ops` CLI、唯一写入身份为持有写权限的运维身份（人经 CLI，或同一身份下的运营定时任务）；Bot 不写台账 `[流程]`；未来技术隔离前置 = 独立 OS 账号/ACL 拒绝 Bot 写台账 + 负向用例通过 `[机制]`。

---

## 4. MVP 最小契约（G1–G4，必填字段合计 40）

| 组 | 对象 | 必填字段（只存引用，不存正文内容） | 字段数 |
|---|---|---|---:|
| G1 | `MetricResult` | `result_id`、`metric_ref`（含定义版本）、`window`、`expected_n`、`numerator`、`exclusions`、`status`（n/d/unknown）、`as_of`、`evidence_refs` | 9 |
| G2 | `Signal` | `signal_id`、`signal_type`、`source_ref`、`subject_ref`、`observed_at`、`dedup_key`、`severity`、`confidence`、`status` | 9 |
| G3 | `Issue` | `issue_id`、`signal_refs`、`status`、`severity`、`owner`、`dedup_key` | 6 |
| G4a | `Repair` | `repair_id`、`issue_id`、`status`、`approval_ref_id`、`orca_task_ref`、`rollback_ref` | 6 |
| G4b | `ApprovalRef` | `approval_ref_id`、`source`、`orca_ref`、`subject_ref`、`scope`、`granted_by`、`granted_at`、`expires_at`、`status`、`evidence_refs` | 10 |
| 合计 | | | **40** |

- `signal_type` 正文最小枚举 5 类：`data_quality`、`threshold`、`drift`、`recurrence`、`manual`；扩展类型列附件 A，正文不预埋取值。
- `ApprovalRef.status` 为 `ACTIVE / EXPIRED / REVOKED`；撤回只追加事件 `revoked_at`、`revoke_reason`，不计入 40 字段。
- `subject_ref` 合并原包 `subject_type` + `subject_id` 为单一引用（如 `repair:<repair_id>`），已记入附件 C 修订记录。
- 事件、来源、能力描述、Expected Occurrence 完整对象不在正文展开，见附件 A；所有时间字段 UTC。
- 守卫与公式另需的台账字段不计入 40 必填：Issue 的 `category`、`duplicate_of`、`blocked_since`，Repair 的 `supersedes_repair_id`；完整定义与其余契约外字段见附件 A.4。

---

## 5. MVP 生命周期

### 5.1 Issue 状态与迁移（10 态）

状态：`OPEN`、`TRIAGED`、`CONFIRMED`、`IN_REPAIR`、`OBSERVING`、`CLOSED`、`REOPENED`、`REJECTED`、`DUPLICATE`、`WONT_FIX`。终态：`CLOSED`（可经 I-11 重开）、`REJECTED`、`DUPLICATE`、`WONT_FIX`。

| # | 迁移 | 触发者 | 守卫 / 必填 |
|---|---|---|---|
| I-1 | `[*] → OPEN` | 系统 / 人工 | 同 `dedup_key` 无任何非终态 Issue 且无 `CLOSED` Issue 才新建；命中 `CLOSED` 不新建，登记复发证据经人工确认后按 I-11 重开；命中 `REJECTED / DUPLICATE / WONT_FIX` 可新建并引用原 Issue；否则仅 occurrence+1 并更新 last_seen |
| I-2 | `OPEN → TRIAGED` | 人工 | severity、owner、category 齐 |
| I-3 | `OPEN / TRIAGED → REJECTED` | 人工 | 拒绝原因 |
| I-4 | `OPEN / TRIAGED → DUPLICATE` | 人工 | `duplicate_of` 指向存在且未终止的 Issue |
| I-5 | `TRIAGED → CONFIRMED` | 人工 | 可复核 Signal/MetricResult 或人工观察记录，附 evidence_refs |
| I-6 | `TRIAGED / CONFIRMED → WONT_FIX` | 人工 | 理由 + approval_ref_id |
| I-7 | `CONFIRMED → IN_REPAIR` | 事件联动 | 本 Issue 某 Repair 首次进入 `APPROVED` 的迁移事件触发一次；同时刻不得有其他活动 Repair |
| I-8 | `IN_REPAIR → OBSERVING` | 事件联动 | 该 Repair 进入 `OBSERVING` |
| I-9 | `OBSERVING → CLOSED` | 系统 | 该 Repair 已 `CLOSED`，窗口到期且无复发 |
| I-10 | `OBSERVING → REOPENED` | 系统 / 人工 | 该 Repair 经 R-17 以 reason=`recurrence` 或 `ineffective` 进入 `REOPENED` 并同步本 Issue；或窗口内确认同 `dedup_key` 复发（须同步置该 Repair 为 `REOPENED`） |
| I-11 | `CLOSED → REOPENED` | 系统 / 人工 | 关闭后确认同 `dedup_key` 复发 |
| I-12 | `REOPENED → IN_REPAIR` | 事件联动 | 新 Repair 首次进入 `APPROVED` 的迁移事件触发一次；以 supersedes 关联上次 Repair |
| I-13 | `IN_REPAIR → CONFIRMED` | 事件联动 | 该 Repair 进入 `VERIFIED_FAIL` / `CANCELLED` / `ROLLED_BACK` / `REJECTED`，且本 Issue 无其他活动 Repair；reason=`repair_terminated`（`DISPATCH_FAILED` 可重申请，不触发本迁移；`REJECTED` 仅在 Issue 仍为 `IN_REPAIR` 时有效） |
| I-14 | `OBSERVING → REOPENED` | 事件联动 | 该 Repair 进入 `ROLLED_BACK`；reason=`rollback` |

### 5.2 Repair 状态与迁移（人工模式；16 态 = 14 可达 + 2 预留不可达）

状态：`DRAFT`、`AWAITING_APPROVAL`、`APPROVED`、`IN_PROGRESS`、`SUBMITTED`、`IN_VERIFICATION`、`VERIFIED_PASS`、`OBSERVING`、`CLOSED`、`REJECTED`、`CANCELLED`、`VERIFIED_FAIL`、`REOPENED`、`ROLLED_BACK`；预留 `DISPATCHED`、`DISPATCH_FAILED`。终态：`CLOSED`、`REJECTED`、`CANCELLED`、`VERIFIED_FAIL`、`REOPENED`、`ROLLED_BACK`；预留态均标注不可达。

| # | 迁移 | 触发者 | 守卫 / 必填 |
|---|---|---|---|
| R-1 | `[*] → DRAFT` | 人工 / 系统 | 所属 Issue 为 `CONFIRMED` 或 `REOPENED`；本 Issue 无其他活动 Repair |
| R-2 | `DRAFT → AWAITING_APPROVAL` | 人工 | 所属 Issue 仍为 `CONFIRMED` 或 `REOPENED`，且本 Issue 无其他 Repair 处于 `AWAITING_APPROVAL` 或活动态；plan_summary、scope、影响面非空 |
| R-2b | `DRAFT → CANCELLED` | 人工 | 放弃草稿，写 reason |
| R-3 | `AWAITING_APPROVAL → APPROVED` | 人工 | 写入 `approval_ref_id`，其 status=ACTIVE、subject_ref 指向本 repair、scope 覆盖动作；且本 Issue 无其他活动 Repair；过期或范围不符须重批 |
| R-4 | `AWAITING_APPROVAL → REJECTED` | 人工 | 拒绝原因 |
| R-5 | `APPROVED → DISPATCHED` | 系统 | **预留 · 人工模式不可达**；仅自动派发启用后按附件 A |
| R-6 | `APPROVED → CANCELLED` | 人工 | 执行前撤回，写 reason |
| R-7 | `APPROVED → DISPATCH_FAILED` | 系统 | **预留 · 人工模式不可达** |
| R-8 | `DISPATCH_FAILED → AWAITING_APPROVAL` | 人工 / 系统 | **预留 · 人工模式不可达**；重申请须新审批引用 |
| R-9 | `DISPATCHED → IN_PROGRESS` | 系统 | **预留 · 人工模式不可达** |
| R-9a | `APPROVED → IN_PROGRESS` | 人工 | 人按批准范围在 Orca 内执行并回填 approval_ref_id、执行者、orca_task_ref；回填时记录审批引用当刻 status 与是否过期，失效则标异常待人工核对，不阻断回填 `[流程]`（台账不校验） |
| R-10 | `IN_PROGRESS → SUBMITTED` | 人工 / 系统 | 登记交付物引用或观测到 Orca outcome 记录 |
| R-10b | `IN_PROGRESS → CANCELLED` | 人工 | 中止或执行失败，reason=`execution_failed` |
| R-11 | `SUBMITTED → IN_VERIFICATION` | 人工 / 系统 | 指派验证者，验证者 ≠ 执行者且会话不同 |
| R-12 | `IN_VERIFICATION → VERIFIED_PASS` | 验证者 | 全部必检项 PASS，或结论 `PASS_WITH_RISK` 且具名批准人书面接受风险并附批准引用；至少 1 条证据引用 + 候选版本确定引用；两种结论分列，不互相折算 |
| R-13 | `IN_VERIFICATION → VERIFIED_FAIL` | 验证者 | 任一必检项 FAIL，附失败证据或复现说明 |
| R-14 | `IN_VERIFICATION → SUBMITTED` | 验证者 | 结论 BLOCKED（缺环境或材料）退回补材，保留阻塞记录 |
| R-15 | `VERIFIED_PASS → OBSERVING` | 系统 | 创建观察窗口，写 observation_window_ref |
| R-16 | `OBSERVING → CLOSED` | 系统 | 窗口到期且无复发 |
| R-17 | `OBSERVING → REOPENED` | 系统 / 人工 | 窗口内复发或观察期无效，reason=`recurrence` 或 `ineffective` |
| R-18 | `IN_PROGRESS / SUBMITTED / IN_VERIFICATION / VERIFIED_PASS / OBSERVING → ROLLED_BACK` | 人工 | 人工回滚完成，写 rollback_ref 与原因；`APPROVED` 未执行，撤回走 R-6 |

### 5.3 守卫与记录

- 活动态 = `APPROVED`、`DISPATCHED`、`DISPATCH_FAILED`、`IN_PROGRESS`、`SUBMITTED`、`IN_VERIFICATION`、`VERIFIED_PASS`、`OBSERVING`（含 2 个预留态）；同一 Issue 同时至多一个 Repair 处于活动态，未终止前不得新建 Repair；同一 Issue 可并存多份 `DRAFT`，但仅 1 份可进入 `AWAITING_APPROVAL` 或之后。
- 所有状态迁移追加写入迁移日志（对象、从/到状态、actor、原因、时间、守卫快照、证据引用），只经 `orca-ops` CLI 追加；非法迁移拒绝并记 `rejected_transition`，状态机外的迁移一律无效。
- 每次 Repair 的关联 Task/Run、批准引用、验证记录、窗口、回滚引用互不覆盖；多次修复保留全部历史尝试。
- QA 验证结论为 PASS / PASS_WITH_RISK / FAIL / BLOCKED / NOT_RUN；`PASS_WITH_RISK` 须具名批准人书面接受风险并附批准引用，结论字段保留 `PASS_WITH_RISK`、不改写为 PASS，可经 R-12 进入 `VERIFIED_PASS`；不接受风险则不得走 R-12（停留 `IN_VERIFICATION` 或人工 R-18 回滚）；未运行测试或仅凭旧版本结果不得通过。
- 观察窗口建议默认 14 天（可配置，待确认）；窗口数据不足时保持 OBSERVING 并标 `data_sufficiency=INSUFFICIENT`，不得关闭 Issue。
- 审批引用过期、撤回或范围变更后，由执行人核对并停止继续执行、在台账标异常并在 Orca 内人工处置；台账不校验、不阻断回填 `[流程]`。

---

## 6. MVP 指标（10 项，全部 CANDIDATE）

| ID | 指标 | 公式（分子 / 分母或样本） | 窗口 / 缺失 | 显示位置 |
|---|---|---|---|---|
| A01 | 有效触发率 | 已确认触发的 occurrence 数 / N_expected | 窗口内应发生 occurrence；缺证据判 unknown | Report |
| A02 | 启动成功率 | 有启动证据的已触发 occurrence 数 / 已触发 occurrence 数 | 同上 | Report |
| A04 | 结果验证通过率 | 满足验收条件的结果数 / 已到期应交付结果数 | 到期为准，未到期 pending 不计分母 | Report |
| A06 | 端到端成功率 | 按计划触发且启动、执行、验收均通过的 occurrence 数 / N_expected | occurrence 级联合判定，≠ A01–A04 乘积 | Report |
| A07 | 未知状态率 | 无法确认结果的 occurrence 数 / N_expected | 不可观测与失败分列 | Report |
| DQ01 | 数据新鲜度 | 有本次成功采集证据的必需来源数 / 必需来源总数 | 每次采集；过期或缺失显式标出 | Report 顶部固定行 `ops_run_freshness` |
| R01 | 验证通过修复率 | 曾进入 IN_REPAIR 的 Issue 中任一关联 Repair 到达 VERIFIED_PASS 的去重 Issue 数 / 曾进入 IN_REPAIR 的去重 Issue 数 | issue cohort；持续有效由 R04 承担（附件 A） | Report |
| R06a | 修复周期 p50 | 首次 CONFIRMED 至 CLOSED 耗时（分钟）的 p50 | 样本不足不报，不补零 | Report |
| R06b | 修复周期 p90 | 首次 CONFIRMED 至 CLOSED 耗时（分钟）的 p90 | 同上 | Report |
| R06c | 平均阻塞时长 | 已关闭 Issue 处于 `blocked_since` 至解除/关闭累计分钟数之和 / 已关闭 Issue 数 | 原因分量登记附件 A；缺记录记 unknown | Report |

规则：一个 ID 只对应一条公式；分母为 0 显示 N/A，不显示 100%；样本不足显示 `INSUFFICIENT_BASELINE`；缺失不补零、不估算；每条结果带窗口、n/d、排除项、as_of、定义版本与证据。V1.0 原文未取得，全部指标在对照原文校准前不得作为考核口径。
基线规则：指标须记录版本、定义、公式、源字段与证据索引、窗口与时区、样本量、纳排与缺失规则、阈值及 owner；先回填可访问历史（标明覆盖起止、缺失区间与来源）再确认参考窗口，仅可比任务/同版本数据比较；首期用固定业务阈值 + 简单滚动中位数/连续窗口，记录最低样本、容忍迟到、季节性与刷新条件；样本不足为 `INSUFFICIENT_BASELINE`；目标配置版本化且不授予写权限；Evidently 仅附件 A 可选。

---

## 7. Report 显示位置规则

- **唯一显示位置**：每个指标只在一个位置显示；Report 只展示其汇总的 10 项 MVP 指标，其余只列链接与取值（MVP 无其他视图时列原生对象引用），不重算、不重绘。
- **七节目录**：总览、定时可靠性、问题修复、团队健康、知识飞轮、工作流定位、数据健康；MVP 中知识飞轮一节标注「未启用（附件 A）」，不留空、不虚构指标。
- **顶部固定行**（行标识 `ops_run_freshness`，非指标 ID、不计入 10 指标）：显示 **DQ01** 的比值与分子/分母、最近成功采集时间、覆盖率、过期/缺失标注；过期标黄、缺失显式标注，始终显示（T18 核对）。
- **四张卡为布局分区**：活跃 / 阻塞 / 知识采用 / 数据健康，每卡 ≤3 个展示字段、合计 ≤10 项；只引用 10 项指标或原生对象取值与链接，不新增指标 ID（知识采用卡在 MVP 显示「未启用」）。
- 每个数字显示窗口、n/d、unknown 与排除数、最后更新时间、指标版本与证据入口；不虚构深链 URL，以稳定 ID 与证据路径定位。
- Report 为只读 Markdown 摘要，不建 Dashboard、不做前端组件。

---

## 8. 阶段门禁与 14 条验收用例

| 阶段 | 范围 | 出口条件 |
|---|---|---|
| M0 | 只读盘点：Orca 版本与 CLI、Bot/Automation、可用数据源与权限、历史可回填范围；可选插件版本/许可/权限审查 | 能力与覆盖矩阵、来源与权限清单、版本固定值清单齐全；未知项显式登记；无安装、无写入 |
| M1 | 原生只读采集、预期触发对账、A01/A02/A04/A06/A07 与基础 Report；可选插件仅在批准的隔离测试环境试用 | 与原生 UI/CLI 交叉核对一致；重复、重启、分页截断可重算；失败反例可复现；插件缺失不阻断 |
| M2 | 历史回填与可比基线、DQ01、Signal/Issue 去重与人工确认、团队健康最小摘要 | 分子/分母/窗口/样本可复算；缺失与迟到回归通过；仍只建议，不执行修复 |
| M3（人工修复段） | 人工批准、人工执行、角色分离的独立验证、观察窗口、人工回滚 | 验证失败不关闭、审批记录齐全、回滚演练留记录、越权尝试被人工识别并拒绝；自动派发无开关 |

| ID | 阶段 | 场景 | 预期结果 |
|---|---|---|---|
| T01 | M1 | 单 Agent / 多 Agent 并行 / 交接 | 原生 Run/Task/Worker ID 与状态吻合；未知关系不伪造 |
| T02 | M1 | 报告 done 但未读当天数据、交付缺项 | 执行终态可记录；A04、A06 不通过 |
| T03 | M1 | 正常触发、错过、重启、Precheck skip、grace | 预期 occurrence 对账精确、原因分列；人工与重试不重复计数 |
| T05 | M1 | 同一事件重复、采集重启、分页截断、迟到数据 | 幂等、缺口可见、修订后重算一致 |
| T06 | M1 | 本地 / SSH / WSL、Codex / Claude、会话恢复、Hook 关闭 | 覆盖矩阵准确；未采到不判为没有使用工具 |
| T12 | M1 | 低样本、零分母、不可比历史、新定义 | 显示 N/A 或 INSUFFICIENT_BASELINE；版本与排除原因可查 |
| T13 | M1 | 可选插件未装、版本或哈希不符、崩溃 | 不装载或停用；Orca 普通运行与核心计算继续 |
| T16 | M1 | 提示词/工具正文、记忆正文、密钥样例混入结构化数据 | 默认不采集、不落库；脱敏负测通过 |
| T04 | M2 | 阻塞与审批等待、失败、取消、超时 | 真实原因与耗时分列；未知不算成功 |
| T07 | M2 | 同一异常多次 Signal、同根因复发 | 去重为同一 Issue；多次 Repair 可追溯；观察失败重开 |
| T18 | M2 | 台账备份恢复、权限故障、指标与报告重算 | 数据与状态不串改；Report 顶部 `ops_run_freshness` 显式提示过期或缺失；恢复留证据 |
| T08 | M3 | 已执行修复但验证 FAIL/BLOCKED，或仅凭旧版本验证 | Issue 不关闭、不出 PASS；保留失败证据与阻塞原因 |
| T09 | M3 | 未授权写入、过期审批、目标变更、绕过审批执行 | MVP 无针对治理台账的独立 `[机制]` 控项：四场景由人工识别、拒绝并留记录；若 Orca 原生或 OS 权限未允许而实际失败，按实测记为原生拒绝并附证据，不预先断言 |
| T10 | M3 | 已批准低风险修复、取消、结果不明、回滚 | 任务引用唯一；结果不明先对账再重试；回滚引用与独立验证证据齐全 |

---

## 9. 开放项

| 事项 | 当前处理 | 关闭条件 |
|---|---|---|
| V1.0 运营指标原文未取得 | 10 项指标全部标 CANDIDATE，不作为考核口径 | 用户提供原文后逐条校准并升 CONFIRMED |
| 基线合并归属（已签认） | 已由用户签认：以 V1.3 与工作区 `orca-v13-architecture/` 合并为唯一基线，对照与裁决见附件 C | 已关闭（2026-12-18）；两份原文保留不动 |
| 写入身份技术隔离未实现 | 仅 `[流程]` 约束；自动修复不开放 | 独立 OS 账号/ACL + 负向用例通过 |
| Orca CLI 写命令名称与参数未实测 | M3 由人工在 Orca 内执行，系统只记录引用 | 只读帮助实测并记录；写入仍须另批 |
| 阈值、观察窗口、端口、保留期为建议值 | 标"建议，待确认"，不写死 | 用户确认或首轮实测数据支持 |
| Needs-me 类跨项目队列归属未取证 | 不写归属结论，MVP 不依赖 | 只读取证两个候选 README 后定 |
| 具名 owner 未指定 | 占位 `<待用户指定>`，不估工时 | 用户批准执行时指定 |
