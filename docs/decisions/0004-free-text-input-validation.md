# ADR 0004: 自由文本入参的校验边界

## 状态

已采纳（M1 垂直切片 1 修复）。

## 决策

- `evaluate --window` 仅接受 `YYYY-MM-DD IANA/Timezone` 的业务日窗口标识，最多 64 个字符；不接受任意标签或正文。
- `reconcile --start/--end` 仅接受带时区的 ISO 时间，最多 64 个字符。解析错误只报告结构性原因，不回显输入。
- 先校验 CLI 参数与配置，再创建或打开可写台账；非法输入失败时不产生台账或结果行。
- Orca trigger 映射为 `scheduled`、`manual`、`retry` 或 `unknown`；未知值不原样持久化，只保留最长 48 字符、字符集受限的摘要。错误不回显 trigger。

## 后果

需要具体业务日窗口的调用方须提供日期和 IANA 时区。摘要仅用于有限排障，不是权威 trigger 值；原始 trigger 不进入台账。
