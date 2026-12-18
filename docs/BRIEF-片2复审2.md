# 独立复审任务书（第 2 轮）：片 2 的 L1–L4 修复 @ `55816c1`

**被审提交**：`55816c1`（分支 `orca-ops-dev/m1-slice2-a02-a04`，含 `ff4d584` / `ec41eec`）
**上一轮复审报告**：`ORCA-OPS-M0\REVIEW-片2复审-d5cb212.md`（已归档）
**本轮修复任务书**：`docs/FIX-M1片2-第1轮.md`（L1–L4）

> 上一轮你已确认无异议的部分（A04 主路径口径、配置 method 封闭、NOT_RUN/BLOCKED 显式、
> Unicode 拒绝、左闭右开端点、外部文本边界、各 allowlist 丢弃未知子键）**不必重复查**。
> 本轮只查 L1–L4 的修复真实性与是否引入回归。

---

## 0. 取用方式

```bash
git -C "D:/5-Project/orca-ops" worktree add --detach "$TEMP/orca-ops-slice2-review2" 55816c1
cd "$TEMP/orca-ops-slice2-review2"
uv sync
```

**不要**动主仓库或别人的工作区；**不要** `git commit/push/merge/切分支`；
**不要**读 Orca 内部数据库；**不访问外部网络**；**不要整包 dump 任何 `--json`**。

## 1. 报告必须写进文件

**完整报告写到 `$TEMP/orca-ops-slice2-review2/docs/reviews/slice2-review2.md`**（不要提交），
最终消息只放四段摘要 + 该路径 + pytest 真实输出。每条结论标 `CONFIRMED` / `UNVERIFIED` / `UNKNOWN`。

## 2. 秘书办已独立复验通过的项（**直接采信为前提，不要重复跑**）

- 干净副本 `uv run pytest` → **116 passed**
- **L1**：CLI 级反例（真实台账：一条 `fired` occurrence + 一条 `completed` run 带 `startedAt`）
  → `orca-ops evaluate --metric A02` 得 **n=1 d=1**（修复前是 n=null d=0 N/A）
- **L2**：直接调用检测函数 `_prose_assertion_violations`，复审员的三种绕过**全部被识别**：
  `open().read()` / `read_text` 包进 list / **helper 间接调用（在 helper 函数里被定位到）** / `read_bytes`；
  合法标识符断言（`pages_fetched`）**不误伤**
- **L3**：A02 的 `inclusion_rule` 已明写「缺 startedAt/dispatchedAt/launchedAt 证据的 fired 仍留在分母」
- **L4**：A01 / A02 / A04 各有一条**走 CLI、用真实台账**的口径用例
- **回归**：五个哨兵泄漏扫描 **0 命中**、`doctor` 不改台账、报告首行 `ops_run_freshness`、
  基线附件 blob 哈希仍 `cfe795f9c5b49991`、`49c7322` 仍是祖先

## 3. 本轮要查的

### R1. L1–L4 的实现真实性

| | 必须独立验证 |
|---|---|
| **L1** | 字段冲突规则是否**明确**（而非"谁后合并谁"碰运气）；occurrence 的归一化 status 是否在任何路径下都不会被 run 的原始 status 覆盖；`{**occurrence, **run}` 这类合并是否已被替换或加了保护；**CLI 层**用例是否真的走 `main([...])` 与真实台账（不是只测库函数） |
| **L2** | 检测面是否覆盖你上一轮实测的三种绕过（并自己再试几种：`Path.read_text()` 不带 encoding、`.splitlines()` 后拼接、字典取值后断言、lambda 包装）；**自动自证**是否真的是常规 pytest 用例（不靠人工改源码）；有无**误伤**（对标识符断言、哨兵字符串断言、路径字符串断言） |
| **L3** | A02 的 `inclusion_rule` 与实现是否一致；A01/A04 的定义是否也需要同样补明 |
| **L4** | 三条 CLI 层用例是否真的能抓到 L1 那类缺陷（请**临时把合并逻辑改坏**确认 A02 的 CLI 用例会红，然后还原） |

### R2. 回归（贴真实输出）

上一轮确认无异议的项目是否仍成立；特别确认 **A01/A04 的 CLI 路径**没有被 L1 的字段改名影响
（字段命名空间若变了，A04 的谓词取字段是否仍然拿得到 `status` / `outputSnapshot` / `error`）。

### R3. 四类同类缺陷（沿用上一轮口径）

1. 自由文本入参/配置/外部值无约束就落库或进报告
2. 失败路径先产生副作用再校验
3. 静默兜底把「没采到」当「没发生」
4. 只有文档散文保证、代码与文档不一致 —— 抽查 ADR 0009 与 `docs/m1-slice2.md` 的每条声称

### R4. 片 3 待办清单

整理一份可直接执行的片 3 清单（把片 1 遗留七条 + 片 2 遗留项一起核对，标出哪些已真正解决）。

## 4. 结论要求

三选一：**「无阻止收口的问题」**（附片 3 清单）/ **「建议继续修」**（逐条附亲自取证的证据）/
**「建议带风险收口」**（写明风险与片 3 如何兜住）。

不要为风格、命名、注释提意见。
