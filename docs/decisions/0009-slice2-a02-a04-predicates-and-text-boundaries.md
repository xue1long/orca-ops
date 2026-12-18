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
7. 测试源码不得含任何包含 `.md` 的字符串字面量；守卫用 AST 扫描测试文件中的全部字符串常量，不依赖 Markdown 的读取方式、调用链或断言形态。`tests/fixtures/` 下的样本路径可作为被测输入例外，但测试只能断言路径处理等结构事实，不得断言样本文本。需机器检查的文档声明应迁移为 `docs/claims/*.toml` 等结构化字段，测试断言字段而非散文。常规 pytest 自证覆盖函数内读取、模块级 lambda、helper 间接、容器包装，以及标识符断言、哨兵字符串断言和 fixture 路径例外。
8. 指标口径回归必须覆盖 CLI 用户路径：真实 SQLite 台账经 `main([... "evaluate", ...])` 调用后断言 `n`、`d`、`status`。A01、A02、A04 各有 CLI 用例；库函数断言不能替代 CLI 回归，因为拼装、字段映射和持久化构成独立路径。

## 后果

短期台账增长随采集尝试数线性增加。指标缺失与验收未通过分开显示，报告保留 `NOT_RUN`、`BLOCKED` 与 unknown 的不同状态。Markdown 字面量守卫只约束静态字符串，不声称完全封死：运行时动态拼接出扩展名（例如 `chr(46) + "md"`）可能绕过扫描；该残余边界超出当前工程理性范围。
