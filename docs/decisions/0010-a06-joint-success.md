# A06 最小切片决策记录

负责人裁定：N_expected 是窗口内 grace 已过的计划 scheduled occurrence。A06 分子须同时满足 occurrence 已 fired、关联原始 run status=completed、存在 startedAt/dispatchedAt/launchedAt 启动证据，以及适用版本化 acceptance predicate verdict=PASS。

执行与 acceptance 分开显示。只有原始 status=failed 明确记录为 execution failure；其余非 completed 状态以及缺状态或启动证据均归 unknown。Acceptance 非 PASS 留在分母，NOT_RUN/unknown 作为 unknown 计数；其他明确 verdict 保留为非通过。禁止推导未记录的终态。

实现边界：复用现有 SQLite 台账、观测投影与谓词执行器；不改变 A01/A02/A04 公式，不添加状态枚举，不触碰生产数据与 ACL。原始 `completed` 在 pilot acceptance 配置中用于 status 谓词，且现有适配器/fixtures 将成功运行映射为 completed。观察源只暴露有限字段，因此该切片不声称区分更多执行失败类别。
