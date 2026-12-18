# ORCA-OPS-ARCH-001 V1.3.1 架构基线 · 附件 A–D

> 配套正文：`ORCA-OPS-ARCH-001_V1.3.1_架构基线_MVP正文_2026-12-18.md`（246 行，sha256 前 16 位 `eed60875dbf31a08`）。本附件为扩展规范、候选名单、合并记录与修订追踪；附件 A 不构成 MVP 依赖，附件 B 不构成采用决定。**已由用户签认（2026-12-18，对话确认）；未冻结，不授权开发、安装或部署。**

---

## 附件 A · 阶段扩展规范（信息性，非 MVP 依赖）

> 只搬迁 V1.3 与既有包的原设计并做已声明修订；不含新增平台设计。进入任一阶段时按各自前置条件与用户批准生效。

### A.1 自动派发前置与 `OrcaWriteGateway`（不实现）

- 前置条件全部满足才允许立项：① 用户明确提出自动派发需求；② 独立 ADR 批准；③ 唯一 dispatch 闸门设计通过审查；④ 台账写入边界已技术化（独立 OS 账号/ACL + 负向用例）；⑤ 负向权限测试通过；⑥ 逐场景批准白名单。
- 接口约束（仅设计，不建代码）：仅接受已 `APPROVED` 的 Repair；`repair_id` 为幂等键；派发前校验 `ApprovalRef` 为 `ACTIVE`、未过期、主体一致、scope 覆盖；只调用经实测的 Orca 原生 CLI；调用失败返回明确分类，不盲目重试；写命令名称与参数 `[待实测]`。
- 预留迁移（手动模式不可达）：`R-5 APPROVED → DISPATCHED`、`R-7 APPROVED → DISPATCH_FAILED`、`R-8 DISPATCH_FAILED → AWAITING_APPROVAL`（重申请须用新审批引用）、`R-9 DISPATCHED → IN_PROGRESS`。
- 自动修复在写入边界技术化并完成负向权限测试前**永不开放**。

### A.2 全量指标注册表（全部 CANDIDATE，待 V1.0 原文校准）

> 含合并时新编 ID：`DQ01`、`DQ02`、`R06c1–R06c3`、`R02a/b`、`R03a/b`（均为合并时拟定或拆分，公式待业务确认）；其余 ID 名称与口径源自 V1.3 §7 与原包 `METRICS.md` 候选口径。

| 指标 ID | 名称 | 口径要点 | 状态 |
|---|---|---|---|
| A01 | 有效触发率 | 已确认触发 occurrence / N_expected | 正文 |
| A02 | 启动成功率 | 有启动证据 occurrence / 已触发 occurrence | 正文 |
| A03 | 执行完成率 | 正常到达原生终态数 / 已启动数；单列成功、失败、取消、超时 | 附件 A |
| A04 | 结果验证通过率 | 满足验收结果数 / 已到期应交付结果数 | 正文 |
| A05 | 按时完成率 | 截止前有效交付 occurrence / 应按时交付 occurrence | 附件 A |
| A06 | 端到端成功率 | occurrence 级联合判定（触发+启动+执行+验收）/ N_expected | 正文 |
| A07 | 未知状态率 | 无法确认结果 occurrence / N_expected | 正文 |
| A08 | 重复触发率 | 非预期重复运行 occurrence / N_expected；另报重复次数，排除授权重试 | 附件 A |
| DQ01 | 数据新鲜度 | 有本次成功采集证据的必需来源数 / 必需来源总数 | 正文 |
| DQ02 | 数据完整率 | 窗口内字段齐备且可解析的记录数 / 应收记录数 | 附件 A |
| R01 | 验证通过修复率 | 曾进入 IN_REPAIR 的 Issue 中任一 Repair 到 VERIFIED_PASS 的去重 Issue 数 / 曾进入 IN_REPAIR 的去重 Issue 数 | 正文 |
| R02a | 问题确认率 | 窗口内首次进入 CONFIRMED 的 Issue 数 / 窗口内首次进入 TRIAGED 的 Issue 数（口径细化待业务确认） | 附件 A |
| R02b | 修复启动率 | 至少一个 Repair 到达 APPROVED 的 Issue 数 / 已 CONFIRMED 的 Issue 数 | 附件 A |
| R03a | 修复执行完成率 | 到达 SUBMITTED 的 Repair 尝试数 / 到达 IN_PROGRESS 的尝试数 | 附件 A |
| R03b | 独立验证通过率 | 到达 VERIFIED_PASS 的尝试数 / 到达 IN_VERIFICATION 的尝试数 | 附件 A |
| R04 | 持续有效解决率 | 已完成规定观察窗口且未复发的问题数 / 已验证且观察截止已到的问题数 | 附件 A |
| R05 | 根因复发率 | 观察期内同根因复发且已解决数 / 具完整观察证据的成熟已解决数 | 附件 A |
| R06a | 修复周期 p50 | 首次 CONFIRMED 至 CLOSED 耗时（分钟）的 p50 | 正文 |
| R06b | 修复周期 p90 | 同上的 p90 | 正文 |
| R06c | 平均阻塞时长 | 已关闭 Issue 处于 `blocked_since` 至解除/关闭累计分钟数之和 / 已关闭 Issue 数 | 正文 |
| R06c1 | 审批等待时长 | 阻塞时间中审批等待原因分量（同上算法） | 附件 A |
| R06c2 | 依赖等待时长 | 阻塞时间中依赖等待原因分量 | 附件 A |
| R06c3 | 数据等待时长 | 阻塞时间中数据等待原因分量 | 附件 A |

其他能力指标（文档正式 ID 待建表，均 CANDIDATE 或 FORMULA_PENDING）：团队健康（活跃 Bot 数、活跃会话日、阻塞/积压/失败趋势、工具授权失效、成本异常——成本按公开价估算仅趋势）；启动资产（文件大小增长、失效引用、启动 Token 估算）；知识检索率、检索采用率、经验候选与写回率、候选验证/发布率；知识复用效果（探索性，附混淆因素，不作因果推断、不进考核、样本不足不展示）；Workflow 效率（Run/Task/Dispatch/尝试数、排队/执行/审批等待/阶段耗时、Tool 失败与耗时、Worktree 初始化时间、交付物缺失率、重试/超时/取消）；数据健康（来源可用率、缺失/迟到/解析失败、可重算比例、回填覆盖、水位）。无 V1.0 原文的公式留空标 `FORMULA_PENDING`，不以猜测充数。

### A.3 Knowledge 生命周期（8 态；引用既有包状态图并新编迁移表）

状态：`CANDIDATE`、`IN_REVIEW`、`APPROVED`、`REJECTED`、`PUBLISHED`、`WITHDRAWN`、`REUSE_OBSERVED`、`SUPERSEDED`。

```mermaid
stateDiagram-v2
  [*] --> CANDIDATE
  CANDIDATE --> IN_REVIEW: 提交评审
  IN_REVIEW --> APPROVED: 人工评审通过
  IN_REVIEW --> REJECTED: 评审拒绝
  APPROVED --> PUBLISHED: 经 Orca 原生机制写入 Skill/Memory 并记录回执
  APPROVED --> WITHDRAWN: 发布前撤回
  PUBLISHED --> REUSE_OBSERVED: 后续任务引用与复用信号
  PUBLISHED --> WITHDRAWN: 失效撤回
  REUSE_OBSERVED --> SUPERSEDED: 被新版本取代
  WITHDRAWN --> [*]
  REJECTED --> [*]
  SUPERSEDED --> [*]
```

| # | 迁移 | 触发者 | 守卫 / 必填 |
|---|---|---|---|
| K-1 | `[*] → CANDIDATE` | 人工 / 系统 | 来源 Issue/Repair/验证引用与适用边界 |
| K-2 | `CANDIDATE → IN_REVIEW` | 人工 | 去重通过，scope 与限制写明 |
| K-3 | `IN_REVIEW → APPROVED` | 人工 | approval_ref_id（具名批准人） |
| K-4 | `IN_REVIEW → REJECTED` | 人工 | 理由 |
| K-5 | `APPROVED → PUBLISHED` | 人工经原生机制 | 写入现有 Skill/Memory/文档并记录 published_ref 回执 |
| K-6 | `APPROVED → WITHDRAWN` | 人工 | 发布前撤回理由 |
| K-7 | `PUBLISHED → REUSE_OBSERVED` | 系统 | 后续任务引用与复用证据 |
| K-8 | `PUBLISHED → WITHDRAWN` | 人工 | 失效原因与目标版本 |
| K-9 | `REUSE_OBSERVED → SUPERSEDED` | 人工 / 系统 | 新版本引用，保留旧记录 |

说明：此为既有包状态图原样搬迁，迁移表为合并时新编（既有包无 Knowledge 迁移表）；本版不新增"回滚/恢复"自动化。知识候选与发布不在 MVP，正文仅保留边界声明。

### A.4 完整数据对象

| 对象 | 字段（完整） |
|---|---|
| Expected Occurrence | `expected_id`、`automation_id`、`schedule_revision`、`scheduled_at`、`due_at`、`timezone`、`occurrence_kind`（scheduled/manual/retry）、`status`（expected/fired/skipped_precheck/missed/unknown）、`grace_until`、`evidence_ref` |
| Capability 描述 | `source`、`scope`、`adapter_version`、`supported_objects`、`supported_fields`、`permission`、`coverage`、`freshness`、`last_verified_at` |
| Event 描述 | `event_id`、`source_event_id`、`type`、`occurred_at`、`observed_at`、`native_ids`（bot/workspace/session/run/task/dispatch/automation）、`raw_status`、`normalized_status`、`schema_version`、`idempotency_key`、`evidence_ref` |
| Provenance 描述 | `evidence_id`、`uri`、`sha256`、`collected_at`、`collector`、`permission_level`、`retention`、`derived_from` |
| Verification（包 §4 原文搬迁） | `verification_id`、`repair_id`、`attempt`、`verifier_id`、`verifier_kind`（human/bot）、`verifier_session_id`（≠ 执行会话）、`candidate_ref`、`checks[]`（每项 `check_id`、`method`、`result`=PASS/FAIL/BLOCKED、`note`、`evidence_refs[]`）、`verdict`（PASS/PASS_WITH_RISK/FAIL/BLOCKED/NOT_RUN）、`independence_basis`、`verified_at`、`approval_ref_id`（PASS_WITH_RISK 接受风险时） |
| ObservationWindow（包 §5 原文搬迁） | `window_id`、`issue_id`、`repair_id`、`dedup_key`、`started_at`、`duration_days`（建议默认 14，待确认）、`status`（OPEN/PASSED/REOPENED）、`closed_at`、`recurrence_signal_ids[]`、`data_sufficiency`（complete/INSUFFICIENT） |
| 契约外台账字段（不计入 40 必填） | Issue：`category`、`duplicate_of`、`occurrence_count`、`first_seen_at`、`last_seen_at`、`blocked_since`；Repair：`supersedes_repair_id`、`plan_summary`、`executor_bot_id`、`executor_session_id`、`orca_run_ref`、`observation_window_id`；Signal/Issue/Repair 的 `evidence_refs`、`reason` |
| 接入契约版本 | `orca.obs/v1` JSON Schema（仅跨进程契约；台账内部表不强制此命名） |

**Signal 类型注册表**

| 类型 | 归属 | 触发条件 / 来源 | 后续动作 |
|---|---|---|---|
| `data_quality` | 正文 5 类 | 采集完整度不达标或 `INSUFFICIENT_DATA`（原包 `missing_data` 在正文归入此型） | 数据健康 Signal；不推断业务失败 |
| `threshold` | 正文 5 类 | 越固定业务阈值或滚动基线（原包 `threshold_breach`、`baseline_shift`） | 人工确认后建 Issue |
| `drift` | 正文 5 类 | 统计漂移报告（原包 `drift_report`）或基线偏离达配置判定，X3 启用后可用 | 人工确认后建 Issue；不自动修复 |
| `recurrence` | 正文 5 类 | 观察窗口或已关闭 Issue 同 `dedup_key` 复发 | I-10 / I-11 |
| `manual` | 正文 5 类 | 用户反馈、秘书办汇总、人工诊断录入（V1.3 §8.1 Signal 来源） | 人工确认后建 Issue |
| `missing` | 扩展（附件 A） | 独立缺失数据信号，与 `data_quality` 区分时使用 | 数据健康；条件启用 |
| `trace_timeout` | 扩展（附件 A） | Span / 运行超时，仅 X1 遥测启用后 | 需确认是否业务失败 |
| `knowledge_gap` | 扩展（附件 A） | 知识缺口，仅 M4 知识飞轮启用后 | 知识候选 |
| `security` | 扩展（附件 A） | 安全审查、越权尝试记录（人工） | 人工处置；不自动修复 |

### A.5 自动化等级（L2 / L3）与 M4

- L2 Scoped Execute：默认禁用；仅在有明确白名单、版本、截止与实际技术限制，且用户预授权具体动作范围时，逐场景开放；先通过真实负向权限测试。缺少技术控制则仅人工执行。
- L3 Human Controlled：安全配置、权限变更、密钥、生产发布、删除或不可逆变更；用户逐次明确审批，底层权限不允许时仍不得执行。
- M4：知识候选与 Skill/Memory 发布采用闭环、团队健康完善、自定义目标（GoalRegistry：metric_id + 目标值 + 窗口 + 生效期 + 失效条件，新目标须版本化，不得借目标配置扩权）、按需薄 CLI。M0–M3 的遥测扩展按条件启用。

### A.6 可选遥测与评估边界（按需，非 MVP）

- **OTel GenAI**：规范处 Development，固定版本/commit 与映射表后才启用；`gen_ai.operation.name` 是属性键，`invoke_agent` 等是值，不写成 `gen_ai.invoke_agent`；Orca 原生 ID 用自定义 `orca.*` 属性；不得伪造父子关系或耗时。无 root/结束时间证据标 partial；原生 Run 不可读时先用 `correlation_id` 与阶段证据，不编造假 Run 编号。

| 事件（V1.3 §9.1 原表搬迁） | OTel 映射意向（需按固定版本核验） |
|---|---|
| Run/Task/Dispatch | 自定义 `orca.orchestration.run / task / dispatch` Span，真实 ID 属性；Run root 可用时建立 |
| Agent 调用 | `gen_ai.operation.name = invoke_agent` |
| Workflow 调用 | `gen_ai.operation.name = invoke_workflow`（规范支持条件复核） |
| 规划 | `gen_ai.operation.name = plan` |
| 工具 | `gen_ai.operation.name = execute_tool`、`gen_ai.tool.name`、`gen_ai.tool.call.id` |
| Memory 检索/写入 | `gen_ai.operation.name = search_memory / upsert_memory`（有事实才映射） |
| 模型/Token/错误 | `gen_ai.request.model`、`gen_ai.usage.input_tokens/output_tokens`、`error.type`（来源可靠才填） |
| Skill | 暂用经核验的自定义 `orca.skill.*`（规范未完整确认独立 Skill 定义） |

- **Opik**：触发条件为确有长期 Trace 查询或多模型评估需求且接受运维成本；仅 OTLP/HTTP（非 gRPC）、每条 Trace 须 Root Span、`opik.trace_id` 按 UUIDv7 要求；默认禁用外部云，隔离本地 POC；不执行不可信 Evaluator 代码（`process` 策略不是安全边界，须用默认无网络、CPU/内存/超时受限的容器或专用非高权限身份，禁止继承密钥）；MCP 默认只读工具。
- **Evidently**：仅在已积累参考/当前数据集、最小样本量与明确统计用例后启用；优先 OSS Python Report/Test；输出只是统计证据，不直接建 Issue、不触发修复。
- **隐私**：默认 metadata-only，不采系统指令、消息、工具参数/结果、文件正文、记忆正文与凭据；opt-in 按目的最小化、脱敏、访问隔离、保留期与可撤回；观测端与执行端隔离；导出用有界队列、超时、有限重试、显式丢弃计数与缺口，后端断线不阻断 Orca。
- **有界 spool（仅遥测扩展）**：MVP 无 spool；启用导出时另立 ADR：JSONL 分段，72 小时或 512 MB 上限先到先删，满则丢弃最旧并计 `drop_count`，永不反压 Orca 或采集线程；治理消费按游标幂等读取。

### A.7 条件验收用例（不在 MVP 正文）

| ID | 阶段 | 场景 | 预期结果 |
|---|---|---|---|
| T11 | M4 | 活跃会话无新知识、重复候选、未经批准知识 | 不强制写记忆；候选不自动升级；复用率凭证据 |
| T15 | X1/X2 | OTel/Opik root、Link、重复重试、后端断线 | 正确 Trace；有界队列；缺口计数；不影响原任务 |
| T17 | X3 | Evidently 参考集变化、低样本、确认漂移 | 数据版本可复现；只出 Signal；不自动执行 |
| T19 | M4 | 新增自定义目标、试图借指标扩权 | 新指标版本可用；越权动作被拒 |

### A.8 回填、目录、基线与运营调度约束（V1.3 §7.4/§10/§11.1 原文搬迁）

**基线规则**

- 每一指标记录版本、定义/目的、公式、源字段与证据索引、窗口与时区、样本量、纳排/缺失规则、阈值及 Owner；仅可比任务/同版本数据比较。
- 首期用固定业务阈值与简单滚动中位数/连续窗口规则；按任务类型与版本分组，记录最低样本、容忍迟到、季节性与基线刷新条件；无足够样本为 `INSUFFICIENT_BASELINE`；不伪造 50%/80%/100% 历史表现；复杂数据或文本分布漂移再启用 Evidently。
- Goal 配置沿用 Metric Contract：目标、对象、目标值、窗口、来源、触发、允许动作/审批、失效条件；新增/改动版本化；需要写权限的动作不能由目标配置直接授予。

**历史回填**

- 先调查 Orca 原生历史、经授权会话记录、文件元数据、人工反馈；OpenCloud 是否可登录、可访问和可回填未核验，不作依赖。
- JSONL 解析版本固定、样本回归、异常行隔离；不得直接批量上传正文；历史优先读元数据；记录来源/范围/权限、覆盖区间、缺页、时区、版本、回填时间、水位；按稳定 ID 去重并保留证据引用 → 重算指标 → 用户确认可用于比较的窗口；缺失不得用 LLM 填造。

**建议最小目录（提案，使用独立获准目录，不写 Orca 内部数据目录）**

```text
orca-ops/
  config/    # sources, metrics, goals, policy references（版本化）
  adapters/  # 原生只读适配；可选 OTel/评估转换
  ops/       # 对账、计算、治理、报告（一个轻量模块）
  data/      # 单一台账（不进 Git）、受控证据引用
  reports/   # 日报/周报、核查与回填报告
  tests/     # 合成 fixture、回归及负向权限用例
```

**运营任务运行方式（建议，非当前已配置）**

- 先人工触发运营脚本并验收，再由用户确认是否用原生 Automation：①日常观察与运营摘要（只读、写获准报告）；②周期基线与数据健康检查（生成 Signal/待确认问题）；③团队健康/知识盘点（元数据与候选）；④修复后观察验证（仅到期验证，按批准的独立工具调用）。
- 复用现有等价定时任务，不按四类名称机械新建四个 Automation；时区、频率、超时、Precheck 与 missed-run grace 由实际负载与业务目标决定；未完成原生测试前不自动注册。
- 防自循环：运营内部健康任务与普通业务任务区分记录；运营任务的失败被记录，但不因递归自触发产生无限修复。

---

## 附件 B · 候选与观察名单（唯一插件事实快照，2026-12-18）

> 仅记录，不实现、不排期、不评复用等级、不投入开发资源；出现真实用例再另行立项并重走源码、许可与权限审查。

| 候选 | 快照版本 / 最低 Orca | 许可证据 | 访问级别 | 处置 |
|---|---|---|---|---|
| Agent Flow（SokpisethNhoeun/agent-flow） | 0.2.2 / 1.4.259 | MIT（仓库 API） | Full access | M1 可选隔离试用（不阻断主线）；不能向部分 Chat Session 发消息；子代理覆盖依赖 Claude/Codex；`done` 只是回合结束 |
| Worklog（ENOSTECH-inc/orca-worklog） | 0.1.0 / 1.4.259 | MIT（仓库 API） | Full access | M1 可选隔离试用；自述不改 Orca DB、零网络、自有存储，未做源码与动态验证；JSONL 兼容性为推断，需固定样例实测 |
| Observability（caocuong2404/orca-observability） | 0.1.0 / 1.4.248 | 仅清单声明 MIT；仓库无 LICENSE 文件；API `license=null` | Full access | **移出正式组件清单，仅待评估候选**；目录锁定 commit `1088663113034296ce8279e63e10e76bfe62b8a4` + contentHash `fb9957d3e21c95a109ba5314584553492e3ab9bef6bcb5548127d74d0c6d21e3`；tag `v0.1.0` 与 `main` 已漂移到 `212160a…`（+6 commits / 9 files）；默认 Ring Buffer 500 条、3 秒轮询；无稳定机器可读导出接口；不投入额外开发资源 |
| Agent Supervisor（juanikitro/orca-agent-supervisor） | 0.2.0 / 1.4.259 | MIT（仓库 API） | Full access | 暂缓（与 Agent Flow 的 Board/Queue/Graph 重叠）；Needs-me 队列归属待只读取证 |
| oacli（薄 CLI 候选） | — | — | — | 候选；仅在重复部署收益明确时评估，不设开发资源 |

- 所有插件均为 Community / unreviewed、Full access：Full access 可访问运行用户可访问的文件、网络与子进程，清单的 read/own 字段不等于沙箱；测试项目 Worktree 不是 OS 沙箱。
- 候选用例（不验收）：T14（Observability 固定 commit 与漂移 tag 行为不同，固定版审查与安装产物匹配）、T20（oacli doctor 无宿主写入、init 预览、执行需授权、幂等）。
- Observability 原四项门禁与 `P0-O`/`P1-O` 细节保留在 Phase 0 B2/B21 只读核查文档，本基线不复制、不排期。

---

## 附件 C · 基线合并记录（用户已签认 2026-12-18）

### C.1 封存（2026-12-18 快照，原文未改动）

| 文档 | 路径 | 行数 | SHA-256 前 16 位 |
|---|---|---:|---|
| 方案 V1.3 | `D:\hp\下载\ORCA-OPS-ARCH-001_V1.3_复用优先多Agent自我运营与进化体系架构方案.md` | 552 | `66a0d3c237356eb3` |
| 既有包主文档 | 工作区 `orca-v13-architecture/ARCHITECTURE.md` | 735 | `d9402f15e42c2914` |
| 既有包生命周期 | `orca-v13-architecture/LIFECYCLES.md` | 255 | `d10d5a668e0ea610` |
| 既有包指标 | `orca-v13-architecture/METRICS.md` | 102 | `2433e5b701e0b4d3` |
| 既有包隐私 | `orca-v13-architecture/SECURITY_PRIVACY.md` | 127 | `a35caee96e761e39` |
| 词表 / 入口 | `GLOSSARY.md` / `README.md` | 163 / 99 | `16dcc4dca1f74a47` / `90a5a9f71631dedf` |
| 本基线正文 | 工作区 `ORCA-OPS-ARCH-001_V1.3.1_架构基线_MVP正文_2026-12-18.md` | 246 | `eed60875dbf31a08` |

两份旧文档保留不动；`SUPERSEDED_BY` 只允许写在工作区副本与附件 C 登记表，不改 `D:\hp\下载` 原件；如需回写原件文件头须用户另行单独批准。

### C.2 节级全量对照（按两份原文标题逐节，非逐行比对）

| 来源章节 | 处置 | 去处 |
|---|---|---|
| V1.3 §0 执行摘要、§1 背景与证据 | 合并收缩 | 正文 §1、§2；证据口径见正文文档控制 |
| V1.3 §2 总体架构（四平面、三层部署） | 收缩 | 正文 §3；三层部署（最小运营版/深度追踪版/高级分析版）保留于本附件 D.3 |
| V1.3 §3 逐模块复用与裁剪 | 收缩 | 正文 §1.1、§3；复用等级表不再逐行展开，候选见附件 B |
| V1.3 §4.1 插件候选、§4.2 Observability 门禁、§4.3 原生接口与覆盖限制 | 移出/保留 | §4.1/§4.2 → 附件 B；§4.3 接口与覆盖限制 → 附件 D.3；正文 §3.1 采集边界 |
| V1.3 §5 运营内核、对象所有权、六组契约、数据可靠性 | 合并收缩 | 正文 §3、§4（G1–G4）；其余契约（Outcome、Capability/Event/Provenance）→ 附件 A.4 |
| V1.3 §6 七 Bot 组织与协作 | 保留 | 附件 D.3（角色职责表） |
| V1.3 §7.1 定时可靠性 | 合并 | 正文 §6（A01/A02/A04/A06/A07）；A03/A05/A08 → 附件 A.2 |
| V1.3 §7.2 问题修复指标 | 合并 | 正文 §6（R01/R06a/R06b/R06c）；R02a/b、R03a/b、R04、R05 → 附件 A.2 |
| V1.3 §7.3 团队健康、知识飞轮、工作流效率 | 保留为扩展 | 附件 A.2；正文 §7 保留四卡布局与七节目录 |
| V1.3 §7.4 基线与自定义目标 | 合并 | 正文 §6（基线规则）；自定义目标 → 附件 A.5；附件 A.8 同步 |
| V1.3 §7.5 运营入口 | 合并 | 正文 §7（显示位置规则） |
| V1.3 §8 自我发现、修复、知识发布、自治权限 | 合并/移出 | 正文 §1.3、§5、§8；Knowledge → 附件 A.3；L2/L3 → 正文 §1.3 + 附件 A.5 |
| V1.3 §9 OTel/Opik/Evidently/隐私 | 移出正文 | 附件 A.6（含 OTel 映射表与有界 spool 规格）；隐私默认值并入正文 §3.3、§8 T16 |
| V1.3 §10 回填、部署、oacli | 合并/移出 | 正文 §2.3（指针）、§3.3、§9；回填规则与最小目录 → 附件 A.8；oacli → 附件 B |
| V1.3 §11 阶段路线、M0–M4、X1–X3、XO | 合并 | 正文 §8（M0–M3）；§11.1 运营调度与防自循环 → 附件 A.8；M4 与 X 系列 → 附件 A、附件 B |
| V1.3 §12 验收测试矩阵 | 归位 | 正文 §8（14 条）；T11/T15/T17/T19 → 附件 A.7；T14/T20 → 附件 B |
| V1.3 §13 继承与变更审查 | 删除重复 | 并入本附件 D（追踪矩阵） |
| V1.3 §14 风险、事实修正、未决项 | 合并 | 正文 §9；风险与未决保留本附件 D.3 |
| V1.3 §15 正式基线冻结决策、§16 参考资料 | 保留 | 本附件 D.3（FG 门禁与参考入口） |
| 既有包 `ARCHITECTURE.md` §0–§1 阅读指引/定位/不变量 | 合并 | 正文 §1；阅读指引不再保留 |
| 既有包 §2 目标、非目标、17 模块落位 | 合并 | 正文 §2.2；17 模块落位由 V1.3 §3 决策取代，候选详见附件 B |
| 既有包 §3 上下文图、§4 容器图与清单 | 合并 | 正文 §3 模块表；不保留图（避免与实际部署不符） |
| 既有包 §4.3 插件表、§4.4 存储 | 合并 | 附件 B（插件）；正文 §2.3、§3.2（存储；spool 属遥测扩展，不入 MVP） |
| 既有包 §5 组件视图（Bridge/Governance） | 移出 | 附件 A.1、A.6；正文 §3.1 四逻辑模块 |
| 既有包 §5.3 `orca.obs/v1` 契约、OTel 映射 | 移出 | 附件 A.4、A.6；正文 §4 G1–G4 |
| 既有包 §6 关键时序与降级矩阵 | 合并 | 正文 §1.1、§3.3；降级要求见正文 §1.2 第 8 条与 §8 T13 |
| 既有包 §7 数据所有权 | 合并 | 正文 §3.2 |
| 既有包 §8 部署边界与配置开关 | 合并 | 正文 §2.3、§9（建议值）；完整端口/保留期默认值留待用户确认 |
| 既有包 §9 MVP/阶段映射（Phase 0–5） | 冲突裁决 | 按附件 C.3 #1 裁定：MVP = M0–M2 + 人工修复段；阶段对照见 C.3 |
| 既有包 §10 质量属性与硬不变量 | 合并 | 正文 §1.2、§5.3 |
| 既有包 §11 ADR 10 条 | 处置 | 见 C.5 |
| 既有包 §12 关联文档、§13 待确认项 | 合并 | 正文 §9；术语沿用 `GLOSSARY.md`，口径沿用 `METRICS.md` 并按其修订 |
| 既有包 `LIFECYCLES.md` §1 Issue 10 态、§2 Repair 15 态、§3–§6、§7 不变量、§8 表清单 | 合并 | 正文 §5（词汇采用包）；§3–§6 字段与规则 → 附件 A.4（含 Verification / ObservationWindow）；Knowledge §6 → 附件 A.3；表清单随 `governance.db` 扩展，不在 MVP 建表 |
| 既有包 `METRICS.md` §1–§4 | 合并 | 正文 §6；全量注册表 → 附件 A.2 |
| 既有包 `SECURITY_PRIVACY.md`、`GLOSSARY.md`、`README.md` | 合并/引用 | 正文 §1.2、§3.3、§4、§8 T16；术语沿用词表；README 仅作为包索引，不重复保留 |

### C.3 冲突裁决（9 个决策点，全部按用户裁定与证据优先级处理）

| # | 冲突 | 裁决 | 依据 |
|---:|---|---|---|
| 1 | MVP 边界：包 §9 Phase 2 = Bridge；V1.3 M1–M2 = 只读运营 | MVP = M0–M2 + 人工修复段（M3）；Bridge/OTel → 后续扩展；M4 → 附件 A | 用户 Q-1=B、Q-2 裁定 |
| 2 | 进程边界：包有 `orca-otel-bridge` 常驻进程 + 治理；V1.3 四逻辑模块 | 正文为单仓单模块 + `orca-ops` CLI，四逻辑职责；不设常驻服务；遥测扩展时另立 ADR 增独立进程 | 更少 MVP 依赖 |
| 3 | 技术栈：包 ADR-0009 Python 3.11+；V1.3 "Python 或 TypeScript 等" | 采用 Python 3.11+ 单栈 | 既有 ADR + 单栈收敛 |
| 4 | 写入闸门：包 `OrcaWriteGateway` 默认关闭；V1.3 无 Gate | MVP 无 Gateway、无自动派发开关；人工批准、人工执行；Gateway 移附件 A 作为未来前置 | 用户 R-01；写入身份不可技术隔离 |
| 5 | 状态词汇：包 Issue 10 / Repair 15 / Knowledge 8；V1.3 Issue 13 / Repair 16 / 无 Knowledge | 采用包词汇并保留 V1.3 `ROLLED_BACK`（Repair 共 16，入口限定 5 态）；Issue 14 条迁移；Knowledge 见 A.3 | 更闭合、有迁移表 |
| 6 | 阶段命名：包 Phase 0–5；V1.3 M0–M4 + X | 正文用 M 编号；对照：Phase 0 → M0；Phase 1 → M1 可选插件；Phase 2 → M1 采集；Phase 3 → 条件评估；Phase 4 → 条件统计；Phase 5 → M3/M4 | 用户 Q-2 |
| 7 | Observability 定位：包 SOURCE_REFERENCE；V1.3 R1 | 移出正式清单与等级表，只入附件 B 候选，不排期 | 用户 R-07 |
| 8 | 跨进程契约：包 `orca.obs/v1`；V1.3 未命名 | 跨进程沿用 `orca.obs/v1`；台账内部表不强制 | 兼容既有包 |
| 9 | 持久化：包 SQLite WAL + spool；V1.3 无 spool | MVP 无 spool；遥测扩展启用时再加有界 spool | 更少依赖 |

### C.4 状态词汇交叉映射

**Issue：V1.3 13 态 → 10 态**

| V1.3 | 归并后 | 说明 |
|---|---|---|
| DETECTED | OPEN | 同义 |
| TRIAGED | TRIAGED | 保留 |
| ACCEPTED | CONFIRMED | 改名 |
| IN_REPAIR | IN_REPAIR | 保留 |
| VERIFYING | 并入 IN_REPAIR | 验证属 Repair 的 IN_VERIFICATION，Issue 不设独立态 |
| OBSERVING | OBSERVING | 保留 |
| RESOLVED | CLOSED | 改名 |
| REOPENED | REOPENED | 保留；增加 I-14 回滚入边 |
| REJECTED | REJECTED | 保留 |
| FALSE_POSITIVE | REJECTED | 原因码 `false_positive` |
| DUPLICATE | DUPLICATE | 保留 |
| WONT_FIX | WONT_FIX | 保留 |
| BLOCKED | 取消独立状态 | 改记录字段 `blocked_since` |

**Repair：V1.3 16 态 → 16 态（包 15 态词汇 + 保留并重定义 `ROLLED_BACK`）**

| V1.3 | 归并后 | 修订 / 说明 |
|---|---|---|
| PROPOSED → DRAFT；APPROVAL_PENDING → AWAITING_APPROVAL；APPROVED → APPROVED | 同左 | 改名 |
| EXECUTING → IN_PROGRESS；EXECUTED → SUBMITTED；VERIFYING → IN_VERIFICATION；VERIFIED → VERIFIED_PASS | 同左 | 改名 |
| OBSERVING → OBSERVING；EFFECTIVE → CLOSED | 同左 | 改名 |
| FAILED → CANCELLED（reason `execution_failed`）；VERIFICATION_FAILED → VERIFIED_FAIL | 同左 | 执行/验证失败归并；合并新增迁移：R-9a `APPROVED → IN_PROGRESS`、R-2b `DRAFT → CANCELLED`、R-10b `IN_PROGRESS → CANCELLED` |
| INEFFECTIVE → REOPENED（reason `ineffective`） | 同左 | 观察期无效由 Repair REOPENED 与 Issue I-10 同步承接 |
| REJECTED / CANCELLED | 保留 | — |
| BLOCKED | 取消独立状态 | 改记录字段 `blocked_since` |
| ROLLED_BACK → `ROLLED_BACK` | 保留 V1.3 名称 | 入口限定 5 个已执行状态（R-18）；`APPROVED` 撤回走 R-6 |

### C.5 既有包 10 条 ADR 处置

| ADR | 结论 | 处置 |
|---|---|---|
| 0001 复用优先、不自建通用观测平台 | 保留 | 正文 §1.1、§2.2 |
| 0002 Orca 为唯一执行与状态真值 | 保留 | 正文 §1.2 第 1 条 |
| 0003 Bridge 在插件宿主之外 | 结论保留，不改 ADR 正文；"Bridge 属 MVP"表述的修订对象是原 `ARCHITECTURE.md` 容器表与 §9 阶段表 | 标注 scope 变更位置在原 `ARCHITECTURE.md` L232/L652 |
| 0004 Opik 仅可选 OTLP/HTTP 后端 | 保留 | 附件 A.6 |
| 0005 OTel GenAI 版本固定 | 保留 | 附件 A.6 |
| 0006 SQLite WAL + 证据引用 + spool | 部分保留：MVP 无 spool，其余保留 | 正文 §2.3、§3.3；spool 规格见附件 A.6（仅遥测扩展，另立 ADR） |
| 0007 治理最小自研 / Phase 5 / 自动修复未授权 | 保留；Phase 时点按本基线阶段表调整；自动修复仍不开放 | 标注 scope amended；正文 §1.2、附件 A.1 |
| 0008 插件固定 commit、Full access | 保留 | 附件 B |
| 0009 Python 3.11+ 单栈 | 采纳 | 正文 §2.3 |
| 0010 不自建 Dashboard / 统一大屏 | 保留 | 正文 §7 |

### C.6 合并修订记录（相对两份原文的新增/改写，已随基线签认）

1. `ApprovalRef` 将原包 `subject_type` + `subject_id` 合并为 `subject_ref`（如 `repair:<id>`）；同步改写 R-3 守卫与 I-6 引用。
2. 同一 Issue 至多一个活动 Repair（活动态 = `APPROVED`、`DISPATCHED`、`DISPATCH_FAILED`、`IN_PROGRESS`、`SUBMITTED`、`IN_VERIFICATION`、`VERIFIED_PASS`、`OBSERVING`，含 2 个预留态）；I-7/I-12 仅由 Repair 首次进入 `APPROVED` 的事件触发一次，已终止 Repair 不再满足守卫；同一 Issue 可并存多份 `DRAFT`，但仅 1 份可进入 `AWAITING_APPROVAL`（R-2 守卫）。
3. `PASS_WITH_RISK` 须具名批准人书面接受风险并附批准引用，结论字段保留 `PASS_WITH_RISK`、不改写为 PASS；可经 R-12 进入 `VERIFIED_PASS`；不接受风险则不得走 R-12（停留 `IN_VERIFICATION` 或人工 R-18 回滚）。
4. `OBSERVING` 数据不足为记录字段 `data_sufficiency=INSUFFICIENT`，非新状态。
5. `ROLLED_BACK`（V1.3 已有）入口限定为 `IN_PROGRESS / SUBMITTED / IN_VERIFICATION / VERIFIED_PASS / OBSERVING`；`APPROVED` 撤回走 R-6，消除语义重复。
6. **新增** `DQ01` 数据新鲜度（正文，源自 V1.3 §7.1"源数据新鲜度"验收要求）与 `DQ02` 数据完整率（附件 A，新编，口径待业务确认）；`R06c` 由 V1.3"审批、依赖、数据等待分别计时"拆为正文总时长单公式 + 附件 A 新编分量 ID `R06c1–R06c3`；`R01` 分母明确为"曾进入 IN_REPAIR 的去重 Issue 数"；`R02a/b`、`R03a/b` 为合并时新编 ID。
7. `signal_type` 正文 5 类（`data_quality / threshold / drift / recurrence / manual`）与原包 `METRICS.md` §4.1 映射：`threshold_breach → threshold`、`baseline_shift → threshold`（扩展期亦可归 `drift`）、`missing_data → data_quality`（扩展期 `missing`）、`recurrence → recurrence`、`drift_report → drift`；`manual` ← 人工/用户反馈（V1.3 §8.1）；扩展 4 类与条件来源见附件 A.4 Signal 类型注册表。
8. 删除正文 §13 重复描述；`display_location` 规则与 4 卡布局写入正文 §6、§7。
9. `I-WRITE` 写入身份与隔离前置写入正文 §3.3；附件 A 引用既有包硬约束（独立性规则、I-04、G5）统一为「角色分离 `[流程]`；台账写入边界技术化并经负向测试前，不表述为系统拒绝」。
10. 正文状态机以表格迁移显式列出（Issue 14 条、Repair 21 条），不再使用可能被误读为强制的流程图节点。
11. I-1 复发优先规则：同 `dedup_key` 命中 `CLOSED` Issue 时不新建，登记复发证据经人工确认后按 I-11 重开；命中 `REJECTED / DUPLICATE / WONT_FIX` 可新建并引用原 Issue。
12. 守卫与公式另需的台账字段（Issue `category`、`duplicate_of`、`blocked_since`；Repair `supersedes_repair_id`）列为契约外台账字段，不计入 40 必填，定义见附件 A.4。
13. R-9a 回填时记录审批引用当刻状态与是否过期，失效只标异常待人工核对，不阻断回填（`[流程]`）；台账不在 `IN_PROGRESS` 入口做技术校验。

**签认**：唯一基线 = ORCA-OPS-ARCH-001 V1.3.1（正文 + 附件 A–D）；状态词汇 = C.4 与正文 §5。用户签认：已签认（2026-12-18 对话确认） 日期：2026-12-18。未签认项（V1.0 指标原文、阈值/窗口/端口/保留期建议值、具名 owner）见正文 §9，保持开放。

---

## 附件 D · 修订追踪与能力保留

### D.1 第一轮问题（R-01…R-23）落点

| 编号 | 主题 | 成品落点 |
|---|---|---|
| R-01 | 审批执行闸门 | 正文 §1.3、§5.2（R-9a）、§5.3；附件 A.1 |
| R-02 | 唯一写入身份 | 正文 §1.2 第 3–4 条、§3.3 第 8 条 |
| R-03 | 正文聚焦 MVP | 正文全文；扩展 → 附件 A |
| R-04 | 对账器归属 | 正文 §3.1 `Metrics.Reconciler` |
| R-05 | UI 节点统一 Report | 正文 §3.1、§7 |
| R-06 | Signal 契约与知识生命周期 | 正文 §4 G2；附件 A.3 |
| R-07 | Observability 移出 | 附件 B；正文无条目 |
| R-08 | Needs-me 队列归属 | 正文 §9 开放项 |
| R-09 | 插件事实单一维护点 | 附件 B 唯一快照 |
| R-10 | 指标拆单公式 | 正文 §6；附件 A.2 |
| R-11 | 状态机闭合 | 正文 §5；附件 A.1；C.4/C.6 |
| R-12 | 指标唯一显示位置 | 正文 §7 |
| R-13 | 唯一基线合并 | 附件 C（C.7，2026-12-18 已签认） |
| R-14 | 知识复用去因果化 | 附件 A.2（探索性，不作因果推断） |
| R-15 | 用例分阶段 | 正文 §8（14 条）；附件 A.7；附件 B |
| R-16 | §13 重复 | 已删除，并入本附件 |
| R-17 | 口径缺陷 | 正文 §6；C.6 第 6 条 |
| R-18 | 元监控 | 正文 §7 顶部 `ops_run_freshness`；§8 T18 |
| R-19 | oacli | 附件 B 候选 |
| R-20 | 契约分域 | 正文 §4（G1–G4）；附件 A.4 |
| R-21 | 依赖泄漏 | 正文 §4 `signal_type` 不含 `trace_timeout`；扩展类型见附件 A.4 Signal 类型注册表 |
| R-22 | Skill 点名 | 正文不点名具体 Skill |
| R-23 | 无 owner | 正文 §9 占位 `<待用户指定>` |

### D.2 二、三轮盲审发现在本成品中的处置（待下一轮独立复核）

| 编号 | 处置位置 | 状态 |
|---|---|---|
| BR3-01 | 正文 §5.1 I-7/I-12/I-13、§5.3；C.6 第 2 条（单事件触发、活动 Repair 唯一、已终止 Repair 不再满足守卫） | 已处置，待复核 |
| BR3-02 | 正文 §1.1 以文字描述业务闭环、不设流程图节点；全文无"技术权限与授权门禁"类节点 | 已处置，待复核 |
| BR3-03 | Observability 仅在附件 B 出现；正文无门禁细节 | 已处置，待复核 |
| BR3-04 | 原 §2.2 三层部署、§4.3 接口与覆盖限制、§6 七 Bot、§14 风险、§16 参考 → 本附件 D.3 与 C.2 | 已处置，待复核 |
| BR3-05 | 正文 §6 DQ01 单公式；R06c 一条公式；分量入附件 A；DQ02 入附件 A | 已处置，待复核 |
| BR3-06 | 正文 §5.2 列 16 态（14 可达 + 2 预留），含 ROLLED_BACK R-18 | 已处置，待复核 |
| BR3-07 | 正文 §4 C.6 第 1 条：`subject_ref` 合并命名并记录修订 | 已处置，待复核 |
| BR3-08 | 正文不再引行号；原引文改写为条款 | 已处置，待复核 |
| BR3-09 | 全文统一"下一轮独立盲审"表述 | 已处置，待复核 |
| BR3-10 | 删除"文件投递"；写入只经 `orca-ops` CLI | 已处置，待复核 |
| BR3-11 | 附件 C.6 第 7 条 signal_type 映射 | 已处置，待复核 |
| BR3-12 | ROLLED_BACK 入口限定 5 态，APPROVED 走 R-6（C.6 第 5 条） | 已处置，待复核 |
| BR3-13 | R01 分母已定义；R02a 口径统一写法（附件 A.2） | 已处置，待复核 |
| BR3-14 | 附件 A.4 列 Capability/Event/Provenance/Expected Occurrence 完整对象 | 已处置，待复核 |
| BR3-15 | 状态等级与"不开放"表述统一（正文 §1.3 表） | 已处置，待复核 |
| BR3-16 | 本表仅记"已处置，待复核"，不称已通过 | 已处置，待复核 |

### D.2b 成品首轮独立盲审（BSR-01…BSR-12）处置（待下一轮独立复核）

| 编号 | 处置位置 | 状态 |
|---|---|---|
| BSR-01 | 正文 §5.1 I-1 增加复发优先规则（命中 CLOSED 不新建、走 I-11）；C.6 第 11 条 | 已处置，待复核 |
| BSR-02 | 附件 A.6（OTel 映射表、Evaluator 限制、有界 spool）；A.8（回填/目录/基准规则/运营调度/防自循环）；A.4（Verification、ObservationWindow 字段）；正文 §2.3、§6 基线规则；C.2/D.4 同步 | 已处置，待复核 |
| BSR-03 | 附件 A.4 Signal 类型注册表（正文 5 类来源 + 扩展 4 类条件）；C.6 第 7 条；D.1 R-21 | 已处置，待复核 |
| BSR-04 | 正文 §4 增契约外台账字段注；§6 R06c 改 `blocked_since`；附件 A.4 契约外台账字段行；C.6 第 12 条 | 已处置，待复核 |
| BSR-05 | 正文 R-9a 守卫改"记录审批当刻状态、失效标异常不阻断"；§5.3 审批过期条目同步；C.6 第 13 条 | 已处置，待复核 |
| BSR-06 | 正文 R-12 增 `PASS_WITH_RISK` 路径与批准引用；§5.3 保留结论字段；C.6 第 3 条 | 已处置，待复核 |
| BSR-07 | 正文 §5.3 活动态枚举含预留态；R-2 增 Issue 状态与唯一 AWAITING 守卫；I-13 去"预留模式"括注；I-10 绑定 R-17 同步；C.6 第 2 条 | 已处置，待复核 |
| BSR-08 | 正文 §6 DQ01 显示位置写"Report 顶部固定行 `ops_run_freshness`"；§7 明示行为锚点非指标 ID、显示 DQ01 比值与 n/d | 已处置，待复核 |
| BSR-09 | 正文 T09 改为可证伪表述：MVP 无独立 `[机制]` 控项，四场景人工识别拒绝留记录；原生/OS 实际失败按实测记证据 | 已处置，待复核 |
| BSR-10 | 附件 C.4 删除未定义的前序修订编号，改引迁移编号 R-9a/R-2b/R-10b/R-18/R-6 | 已处置，待复核 |
| BSR-11 | 附件 C.5 ADR-0006 改"spool 规格见 A.6（仅遥测扩展，另立 ADR）" | 已处置，待复核 |
| BSR-12 | 附件 C.6 第 6 条改为"新增"并逐项列 DQ01/DQ02/R06c1–3/R02a/b/R03a/b；A.2 表头注明新编 ID | 已处置，待复核 |

### D.3 保留的原架构内容（不进入 MVP 正文，不删除）

**七 Bot 职责映射（V1.3 §6，按历史团队角色；实际 Bot ID 与权限待 M0 现场确认）**

| 角色 | 运营职责 | 边界 |
|---|---|---|
| 研发秘书办 | 唯一常规用户入口；需求澄清、Outcome 确认、监督协调、异常整理、分派、决策回流 | 不代行专业验收，不批准自身越权 |
| 产品部 | 验收条件、业务目标、适用任务定义、效果复核 | 不修改指标分母掩盖失败 |
| 架构部 | 根因、技术方案与模块边界、风险评估、适配器设计 | 不在修复者身份下自行终验 |
| 开发部 | 按授权实现修复、提交候选版本、自测与回滚方案 | 不自行批准、不得签发最终独立验证 |
| 测试部 | 核查证据、独立测试、反例与回归、观察复验 | 若参与修复须换独立验证者 |
| 安全部 | 源码/供应链、权限与数据去向审查、越权反例、门禁建议 | 不把插件 capability 或提示词当技术安全保证 |
| 交付部 | 交付文档、发布前检查、报告归档、知识候选整理 | 发布受真实授权约束，不替代 QA |

**原生接口与覆盖限制（V1.3 §4.3，现场复核）**

- 优先核对 Host API 1.10 参考（`agents.list`、`agent.listSessions`、`workspace.list`、`project.list`、`automation.list`、状态事件与公开 Hook）；CLI 只读命令候选：`orca automations list --json`、`show <id> --json`、`runs --id <automationId> --json`，其余子命令按实际 help 验证，不编造写接口。
- 已知限制：`automation.list` 报告有 200 条上限与 Prompt 截断；Hook 覆盖不一致（仅部分 Claude POSIX PreToolUse 可等待决策、SSH/WSL 未覆盖、人工直输不可捕获、OSC 7501 无完整字段、异常超时可能放行），故 Hook 不能作为全局安全闸门。
- 采集优先级：Orca CLI → Hook 元数据（可关闭）→ 只读会话文件兜底；缺失标 `partial/unknown`，不把未采到当作未发生。

**三层部署（V1.3 §2.2，MVP 仅第一层）**

| 层级 | 必需 | 可选 | 不可用时 |
|---|---|---|---|
| 最小运营版 | Orca、只读适配、指标/治理内核、文件或 SQLite、Markdown 报告 | Agent Flow、Worklog（M1 隔离试用） | 插件缺失不阻断对账、治理与报告 |
| 深度追踪版 | 最小运营版 | OTel SDK/Exporter + 可选 Trace 后端 | 停止导出并记缺口，不影响 Orca |
| 高级分析版 | 最小运营版 | 统计评估库 | 仍用确定性阈值与滚动基线，不自动修复 |

**风险与未决（V1.3 §14 摘要）**：插件许可/版本/安装状态未证实（见附件 B）；Host API 覆盖与 Hook 限制未实测；历史回填来源可得性未核验；指标阈值、自动修复白名单未知；外部组件运维与可替换性风险通过"可选、可停用、不阻断主线"约束；指标诱导与知识污染通过不可静默变更的契约、独立验证与候选审核约束。

**正式基线冻结门禁（FG，当前未启动）**：FG01 V1.0/V1.1 资产继承无实质遗漏；FG02 与 REV-003 决策一致；FG03 所有权/引用/最小部署/失败边界明确；FG04 指标样本与反例可复现；FG05 七 Bot 与实际能力/数据源/权限映射核验；FG06 插件固定版本/许可/安全/关闭路径过门禁；FG07 独立验证、技术权限、回滚与复发负向测试通过；FG08 独立盲审通过且用户批准。

**参考入口（V1.3 §16）**：Orca `https://github.com/stablyai/orca`；Host API `docs/reference/plugin-host-api.md`；Automation `https://orca.dev/docs/cli/automations`；Agent Flow `https://github.com/SokpisethNhoeun/agent-flow`；Worklog `https://github.com/ENOSTECH-inc/orca-worklog`；Observability `https://github.com/caocuong2404/orca-observability`；Agent Supervisor `https://github.com/juanikitro/orca-agent-supervisor`；Opik `https://github.com/comet-ml/opik`；Evidently `https://github.com/evidentlyai/evidently`；OTel GenAI `https://github.com/open-telemetry/semantic-conventions-genai`。以上链接未在本轮访问。

### D.4 能力保留矩阵（18 域）

| # | 能力域 | 原内容 | 去处 |
|---:|---|---|---|
| 1 | 自动化可靠性 | A01–A08 | 正文 §6 五项（A01/A02/A04/A06/A07）+ 附件 A.2（A03/A05/A08） |
| 2 | 修复指标 | R01–R06 | 正文 §6（R01/R06a/R06b/R06c）+ 附件 A.2（R02a/b、R03a/b、R04、R05、R06c1–3） |
| 3 | 团队健康与子度量 | 活跃、启动资产、阻塞等 | 正文 §7 四卡；全量指标附件 A.2 |
| 4 | 基线/成熟度语义 | 基线规则、N/A、INSUFFICIENT | 正文 §6；附件 A.8 |
| 5 | 七类运营视图 | 7 节目录 | 正文 §7 |
| 6 | 自定义目标与风险分级 | Goal、窗口、分级 | 附件 A.5 |
| 7 | 自动化等级 | L0–L3 | 正文 §1.3；L2 前置附件 A.5 |
| 8 | Issue 生命周期 | 13 态 | 正文 §5（10 态，归并见 C.4） |
| 9 | Repair 生命周期、审批、执行 | 16 态 | 正文 §5（16 态）；自动派发路径附件 A.1 |
| 10 | 独立验证、观察、回滚 | 三项 | 正文 §5（R-12、R-15–R-18）+ §8 |
| 11 | 知识飞轮 | 候选→发布→复用 | 附件 A.3、A.2 |
| 12 | OTel 遥测映射 | 映射表 | 附件 A.6（含 8 行事件映射表与有界 spool） |
| 13 | Opik / Evidently | Trace、评估、漂移 | 附件 A.6 |
| 14 | 隐私基线 | 默认不采集、白名单、只存引用 | 正文 §1.2、§3.3、§8 T16；附件 A.6 |
| 15 | 回填与目录 | backfill、目录 | 附件 A.8（回填规则与最小目录）；正文 §2.3（指针）、§3.3 |
| 16 | 自动化触发与防自循环 | 4 类调度、防递归 | 附件 A.8（四类运营任务、不机械新建四 Automation、防自循环）；正文 §8 |
| 17 | 阶段/门禁/测试 | M0–M4、FG、T01–T20 | 正文 §8；附件 A.7；附件 B；本附件 D.3 |
| 18 | oacli | 建议命令 | 附件 B 候选 |

*附件结束。本文件不构成审查通过或冻结；已由用户签认（2026-12-18）。*
