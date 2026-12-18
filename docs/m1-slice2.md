# M1 垂直切片 2：A02、A04 与验收谓词

## 实现

- A02 以窗口内 fired occurrence 为分母；关联 run 的 `startedAt`、`dispatchedAt` 或 `launchedAt` 存在时计入分子。skipped_precheck 与 missed 排除。
- A04 对窗口内到期且非 pending 的计划结果计分母。配置谓词仅可访问已采集元数据；版本化声明见 `config/acceptance.toml`，method 仅支持 field_eq、field_falsy、field_truthy、field_in。输出含 checks、NOT_RUN/BLOCKED 计数；谓词命中不等于业务成功。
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
| 散文断言 lint | AST 扫描测试函数及同文件 helper 的调用链，识别 Markdown 路径（含先赋给变量的路径）、文件读取调用（`read_text`、`read_bytes`、`open`、`read`）与其中 assert | 含空白或非 ASCII 的字符串断言违规；标识符形态常量允许 | lint 用例在内存中注入四种绕过样例（`Path.open().read()`、列表包裹 `read_text()`、变量路径与 `read_bytes()`、不同形参名的 helper 传递），断言拦截；另注入合法标识符断言确认不误伤 |

机器可读文档守卫不得对散文内容作断言。lint 通过 AST 建立同文件函数调用关系；若测试入口可达的调用链含 Markdown 路径引用和读取调用，则检查该链中各函数的 `assert` 字符串常量，包含空白或非 ASCII 即拒绝。自证样例直接传给检测函数，不依赖人工修改源码。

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

A06/A07、R01/R06a-c、Signal、Issue、Repair、ApprovalRef、自动修复、自动派发和 OrcaWriteGateway 均未实现。试点验收配置只判断 metadata，不能替代人工业务验收。采集尝试的保留期尚待用户决定。
