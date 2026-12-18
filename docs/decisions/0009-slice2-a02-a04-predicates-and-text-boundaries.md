# ADR 0009：M1 片 2 指标、谓词与文本边界

- 状态：已采纳
- 日期：2026-12-19

## 决定

1. A02 分母只含窗口内 `status=fired` 的 occurrence；`skipped_precheck` 和 `missed` 排除。分子只计关联 run 存在 `startedAt`、`dispatchedAt`、`launchedAt` 任一启动元数据的 occurrence；缺启动证据留在分母。
2. A04 分母是窗口内已到期的计划结果；pending 排除。验收只对已投影、已采集元数据求值，谓词字段采用封闭 allowlist，正文与外部代码均不可达。谓词通过只是元数据验收命中，不表示业务成功。
3. 谓词 method 固定为 `field_eq`、`field_falsy`、`field_truthy`、`field_in`。缺字段按配置输出 `NOT_RUN` 或 `BLOCKED`；两者显式报告但不进分子。每项 check 仅留结构性 note 和证据引用。
4. 配置文本拒绝 Unicode 类别 Cf 与 Cc。允许其他字符，包括中文。外部自由文本 `name` 与 `workspaceDisplayName` 可保留，最长 128 字符；超限截断并写入对应 `*Truncated` 标记，遇 Cf/Cc 拒绝采集。该类文本不进入指标公式字段。
5. 时间窗口为左闭右开。采集尝试追加保存，run observation 按稳定 source ID 幂等；历史记录会持续增长，不自动删除或改写。保留期与压缩策略须待用户批准后另行实施。

## 后果

短期台账增长随采集尝试数线性增加。指标缺失与验收未通过分开显示，报告保留 `NOT_RUN`、`BLOCKED` 与 unknown 的不同状态。
