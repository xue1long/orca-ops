# Orca Automation 采集字段基线（实测，2026-12-19）

> 来源：受控试点 `orca-ops-pilot-hourly`（automation `a87c384f-8137-4c31-bac7-71e76963b2de`）的第 1 次运行，
> 取自 `orca automations runs --id <automationId> --json` → `result.runs[]`。
> 原始样本：`C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\evidence\pilot.runs.P1.json`。
> 依据：基线正文 §3.3 第 7 条（metadata-only）、§6 指标口径、§7 显示规则；M0 报告 §3.4 P1–P8。

---

## 1. `runs[]` 单条记录的完整字段（实测）

| 字段 | 类型 | 分类 | 采集建议 |
|---|---|---|---|
| `id` | str(36) | 标识 | ✅ 采集（run 稳定 ID） |
| `automationId` | str(36) | 标识 | ✅ 采集 |
| `runNumber` | int | 计数 | ✅ 采集 |
| `scheduledFor` | int(epoch ms) | 时间 | ✅ 采集 → `scheduled_at` |
| `startedAt` / `dispatchedAt` / `createdAt` / `launchedAt` | int(epoch ms) | 时间 | ✅ 采集 → `started_at` / `completed_at` 等映射 |
| `status` | str | 状态 | ✅ 采集（`completed` / `pending` / `running` / `skipped_precheck` / …） |
| `trigger` | str | 口径关键 | ✅ 采集（实测 `manual`；计划触发应为 `scheduled`）→ 决定 `occurrence_kind` |
| `error` | obj\|null | 失败证据 | ✅ 采集**结构**（错误类型/消息为正文，须脱敏或只取类型） |
| `precheckResult` | obj\|null | 状态证据 | ✅ 采集（跳过原因；**内容可能含命令输出正文** → 只取退出码与状态） |
| `runContext` | dict | 上下文 | ✅ 采集 `kind` / `repoId` / `hostId`；`path` 属本地路径 → 按需脱敏 |
| `sourceContext` | obj\|null | 上下文 | ⚠️ 通常为 null；非空时按正文处理 |
| `workspaceId` | str(89) | 标识 | ✅ 采集 |
| `workspaceDisplayName` | str | 标识 | ✅ 采集 |
| `sessionKind` | str | 上下文 | ✅ 采集（实测 `terminal`） |
| `chatSessionId` / `terminalSessionId` / `terminalPaneKey` / `terminalPtyId` | str | 标识 | ✅ 采集（原生对象引用；不复制会话正文） |
| `startedBy` | dict{sessionId} | 标识 | ✅ 采集 |
| `usage` | dict | 用量/成本 | ✅ 采集**计数与金额**：`status/provider/model/inputTokens/outputTokens/cacheReadTokens/cacheWriteTokens/reasoningOutputTokens/totalTokens/estimatedCostUsd/estimatedCostSource/unavailableReason`；`providerSessionId`、`attribution` 按可关联标识处理（排除原值） |
| **`title`** | str | **正文级** | ❌ **排除**（实测 "orca-ops-pilot-hourly run 1"，属自由文本） |
| **`outputSnapshot.content`** | str | **正文级** | ❌ **排除**（实测为 Agent 回复正文 "PILOT-OK"） |
| `outputSnapshot.format` / `capturedAt` / `truncated` | str/int/bool | 元数据 | ✅ 采集（`truncated` 是覆盖率证据，**必须采**） |

## 2. 关键结论

1. **正文字段确实出现在 Automation 运行记录里**：`title` 与 `outputSnapshot.content` 都是自由文本。
   M0 教训（整包 dump 会落正文）在 Automation 这条路径上**同样成立**，因此
   `adapters/orca_cli.py` 的白名单**必须逐字段列出**，不能整包透传。
2. **`trigger` 字段是 occurrence 口径的关键**：附件 A.2 的 `occurrence_kind`（scheduled/manual/retry）
   应由 `trigger` 映射，而非猜测。实测手动触发为 `manual`。
3. **`precheckResult` 是 skipped_precheck 的证据位**，`outputSnapshot.truncated` 是截断/覆盖率证据位，
   两者都是基线 §3.3 第 4 条「记录缺页、水位、解析失败」要求的落点。
4. **`usage` 自带 `estimatedCostUsd`**，可直接支撑附件 A.2 的成本趋势项（仅作趋势，不作考核）。

## 3. 采集器必须保留的「缺口可见性」字段

`outputSnapshot.truncated`、`precheckResult`、`error`、`status`、`trigger` —— 缺任何一个，
就会把「没采到」误判成「没发生」，直接违反基线 §1.2 第 2 条与 §3.3 第 4 条。
