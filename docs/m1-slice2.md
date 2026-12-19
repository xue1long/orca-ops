# M1 垂直切片 2：A02、A04、A06 与验收谓词

## 实现

- A02 以窗口内 fired occurrence 为分母；关联 run 的 `startedAt`、`dispatchedAt` 或 `launchedAt` 存在时计入分子。skipped_precheck 与 missed 排除。
- A04 对窗口内到期且非 pending 的计划结果计分母。配置谓词仅可访问已采集元数据；版本化声明见 `config/acceptance.toml`，method 仅支持 field_eq、field_falsy、field_truthy、field_in。输出含 checks、NOT_RUN/BLOCKED 计数；谓词命中不等于业务成功。
- A06 的分母为窗口内 grace 已过的计划 scheduled occurrence。分子要求 occurrence 已 fired、关联原始 run status 为 completed、存在 startedAt/dispatchedAt/launchedAt 启动证据，且适用的版本化 acceptance predicate 独立 PASS。执行与验收结果分别输出；未识别状态及缺证据归 unknown，只有明确的 failed 是执行失败。
- 报告 fixture、JSON model 与 Markdown 渲染只接收结构化 allowlist；check 的 note 不回显被检查值。
- 配置文本拒绝 Unicode Cf/Cc，允许中文。automation name 与 workspaceDisplayName 长度最多 128；超长截断并置 `nameTruncated` / `workspaceDisplayNameTruncated`。控制符与格式符输入拒绝。它们不参与指标字段与公式。
- 时间窗口使用左闭右开。采集尝试每次追加，run 观测按 source ID 幂等。历史会持续增长；未获用户批准前不自动删除或压缩。
- CLI 评估时，occurrence 归一化字段占顶层命名空间，关联观测完整收在 `run` 子对象中；同名字段冲突时 occurrence 字段优先且不被 run 原始字段覆盖。A02 从 `run` 中读取启动时间，A04 谓词也只读取该子对象。

## 守卫自证清单

每项均由常规 pytest 注入异常输入或错误形状完成，不依赖人工编辑源码。测试自身失败即代表变异未被守卫捕获。

| 守卫 | 自动变异 | 变异后的预期结果 | 自证结果 |
|---|---|---|---|
| 指标文本 Unicode 安全 | 逐个注入 U+200B、U+202E、U+00AD、U+0001 | 配置拒绝 | pytest 断言 ConfigError |
| 窗口端点 | 注入 instant == end | 记录不计分母 | pytest 断言 N/A / d=0 |
| 外部文本边界 | 注入 140 字符 name/workspaceDisplayName 和 unknown sentinel | 截到 128、有标记；unknown 丢弃 | pytest 断言长度、标记与 sentinel 缺席 |
| automation allowlist | 在 automation 注入 unknown 子键 | 投影不含该键 | 同一变异矩阵测试检查序列化无 sentinel |
| run allowlist | 在 run 注入 unknown 子键 | 投影不含该键 | 同一变异矩阵测试检查序列化无 sentinel |
| runContext allowlist | 在 runContext 注入 unknown 子键 | 子对象投影不含该键 | 同一变异矩阵测试检查序列化无 sentinel |
| startedBy allowlist | 在 startedBy 注入 unknown 子键 | 子对象投影不含该键 | 同一变异矩阵测试检查序列化无 sentinel |
| outputSnapshot allowlist | 在 outputSnapshot 注入 unknown 子键 | 子对象投影不含该键 | 同一变异矩阵测试检查序列化无 sentinel |
| precheckResult allowlist | 在 precheckResult 注入 unknown 子键 | 子对象投影不含该键 | 同一变异矩阵测试检查序列化无 sentinel |
| error allowlist | 在 error 注入 unknown 子键 | 子对象投影不含该键 | 同一变异矩阵测试检查序列化无 sentinel |
| usage allowlist | 在 usage 注入 unknown 子键 | 子对象投影不含该键 | 同一变异矩阵测试检查序列化无 sentinel |
| report fixture allowlist | 在 check fixture 注入额外敏感子键 | fixture model 丢弃该键 | pytest 断言敏感 sentinel 缺席 |
| 谓词字段封闭性 | 给输入添加正文哨兵而不声明该字段 | 产生 NOT_RUN，不读正文 | pytest 检查结果结构和哨兵缺席 |
| 测试源码 Markdown 字面量守卫 | AST 仅扫描 `test_*.py`；含 `.md` 的字面量通常违规，但 `tests/fixtures/*.md` 路径有宽泛豁免 | 如需机器检查文档声明，将声明迁移为结构化 TOML 字段 | pytest 自证函数内读取、模块级 lambda、helper 间接与容器包装均被拦；标识符断言、哨兵字符串断言与 fixture 路径样例通过 |

守卫只扫描 `test_*.py` 文件。`.md` 字面量通常会被拒绝，但 `tests/fixtures/*.md` 路径有宽泛豁免，因此不能据此保证所有 fixture Markdown 正文都未被断言。需要机器检查“文档声明了 X”时，应将声明迁移到 `docs/claims/*.toml` 等结构化文件，并由测试断言具体字段；散文内容不由测试读取或断言。当前测试没有文档散文断言，因此无需新增 claims 文件。自证由常规 pytest 用例自动执行。

该守卫检查静态字符串字面量，不声称完全封死绕过：动态拼接 `.md` 路径（例如运行时用 `chr(46) + "md"`）可能绕过扫描。测试应保持路径字面量可审查。独立复审未发现当前失败测试或迁移阻塞；复审记录 `uv run pytest -q` 为 116 passed，此处不代表本次合并工作区新跑了测试。

## A02/A04 纳排及状态

| 指标 | 分母 | 分子 | 排除 / 缺口 |
|---|---|---|---|
| A02 | fired occurrences | 有明确启动时间字段的 fired occurrence | skipped_precheck、missed 不入分母；缺启动证据仍在分母 |
| A04 | 已到期且非 pending 的计划结果 | 谓词 verdict=PASS | NOT_RUN、BLOCKED、FAIL 不进分子；pending 不进分母；分母为零为 N/A |

两指标的窗口都按业务日时区映射为 UTC 左闭右开区间。最小样本不足显示 INSUFFICIENT_BASELINE；采集未知不折叠成失败或零值。

## CLI 口径回归用例

口径类断言覆盖用户实际运行的路径：测试建立真实 SQLite 台账，调用 `main([... "evaluate", "--metric", ...])`，再检查 CLI JSON 的 `n`、`d` 与 `status`。A01、A02、A04 各有独立用例；A02 用 completed run 关联 fired occurrence 验证两个状态命名空间不会冲突，A04 验证到期项的 PASS 谓词计入分子。库函数测试保留用于定位公式逻辑，但不替代 CLI 路径回归。

## 验证

本说明的机器可执行守卫在 `tests/test_m1_slice.py`。本轮完成时的 pytest 实际输出记录在 `docs/reviews/slice2-round1.md`。

## 未实现

A07、R01/R06a-c、Signal、Issue、Repair、ApprovalRef、自动修复、自动派发和 OrcaWriteGateway 均未实现。A06/A04 验收谓词只判断采集到的 metadata，不能替代人工业务验收；当前采集投影不提供更细致的通用终态分类。采集尝试的保留期尚待用户决定。
