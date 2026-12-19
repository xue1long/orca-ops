# ADR 0005: 槽位级采集完整性证据

## 状态

已采纳（M1 垂直切片 1 修复）。

## 决策

- 完整性按 planned slot 判断。对于每个槽位，只考虑同 automation 且 `observed_at >= grace_until` 的观测，并采用其中时间最新的一条作为该槽位证据。
- 槽位缺少匹配 run、且存在一条完整观测（`truncated=0`）时判 `missed`；最新覆盖证据被截断时判 `unknown`；没有到达 grace 界的观测时也判 `unknown`。
- `observations.truncated` 数据库列是唯一真值。reconcile 将使用的观测时间及截断状态写入 occurrence 行，并在报告中逐槽位展示。
- payload 解析失败的观测必须可见：继续处理其他观测，将该行按截断证据处理以阻止缺记录误判为 missed，并在 doctor 与报告中展示失败条数和 automation ID。

## 被否方案

- 按 automation 只看全局最新观测：拒绝，因为不同时段的计划槽位可能没有被该次采集覆盖，且整 automation 会被统一判为 unknown 或 missed。
- 对没有后续观测的槽位按完整采集判 missed：拒绝，因为没有到期后的观测无法证明该槽位已被采集。
- 从 payload 恢复截断状态：拒绝，因为旧台账、人工写入或不完整 payload 会导致状态无法可靠恢复，数据库列才是持久化事实来源。
- 静默丢弃损坏 payload：拒绝，因为损坏会隐藏采集失败，并把缺失 run 误导成正常完整性判断。

## 后果

对账需要按槽位查找时间证据，occurrence 台账会保留该证据。解析失败仍允许其他记录继续进入对账，但相关 automation 的受影响槽位保持 unknown，错误计数可供 doctor 和报告审阅。
