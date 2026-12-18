# ADR 0009：M1 片 2 指标、谓词与文本边界

- 状态：已采纳
- 日期：2026-12-19

## 决定

1. A02 分母只含窗口内 `status=fired` 的 occurrence；`skipped_precheck` 和 `missed` 排除。分子只计关联 run 存在 `startedAt`、`dispatchedAt`、`launchedAt` 任一启动元数据的 occurrence；缺启动证据留在分母。
2. A04 分母是窗口内已到期的计划结果；pending 排除。验收只对已投影、已采集元数据求值，谓词字段采用封闭 allowlist，正文与外部代码均不可达。谓词通过只是元数据验收命中，不表示业务成功。
3. 谓词 method 固定为 `field_eq`、`field_falsy`、`field_truthy`、`field_in`。缺字段按配置输出 `NOT_RUN` 或 `BLOCKED`；两者显式报告但不进分子。每项 check 仅留结构性 note 和证据引用。
4. 配置文本拒绝 Unicode 类别 Cf 与 Cc。允许其他字符，包括中文。外部自由文本 `name` 与 `workspaceDisplayName` 可保留，最长 128 字符；超限截断并写入对应 `*Truncated` 标记，遇 Cf/Cc 拒绝采集。该类文本不进入指标公式字段。
5. 时间窗口为左闭右开。采集尝试追加保存，run observation 按稳定 source ID 幂等；历史记录会持续增长，不自动删除或改写。保留期与压缩策略须待用户批准后另行实施。
6. CLI 组合指标输入时，occurrence 的规范化字段保留在顶层，关联 run 的原始观测完整放入 `run` 子对象。命名空间冲突遵循明确优先级：顶层仅属于 occurrence，run 字段不得覆盖 occurrence 字段；A02 的启动证据从 `run` 读取，A04 谓词以 `run` 为输入。
7. 散文断言 lint 采用 AST 检测测试函数及同文件 helper 的调用链。入口可达链同时引用 Markdown 路径（包括先赋给变量的路径）并包含 `read_text`、`read_bytes`、`open` 或 `read` 调用时，该链内 assert 的字符串常量若含空白或非 ASCII 即违规；标识符形态字符串（如 `pages_fetched`）允许。常规 lint 用例向检测函数传入 `Path.open().read()`、容器包裹 `read_text()`、变量路径、跨 helper 参数传递等坏样例，并用标识符样例验证不误伤。
8. 指标口径回归必须覆盖 CLI 用户路径：真实 SQLite 台账经 `main([... "evaluate", ...])` 调用后断言 `n`、`d`、`status`。A01、A02、A04 各有 CLI 用例；库函数断言不能替代 CLI 回归，因为拼装、字段映射和持久化构成独立路径。

## 后果

短期台账增长随采集尝试数线性增加。指标缺失与验收未通过分开显示，报告保留 `NOT_RUN`、`BLOCKED` 与 unknown 的不同状态。
