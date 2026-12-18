# 独立复审任务书：M1 垂直切片 2 @ `d5cb212`

**被审提交**：`d5cb212`（分支 `orca-ops-dev/m1-slice2-a02-a04`）
**前置**：M1 片 1 已收口（`docs/M1-片1-收口记录.md`）
**本片目标**：A02 启动成功率 + A04 结果验证通过率 + 验收谓词落地
**设计依据**：`docs/adapters/acceptance-predicates.md`（谓词设计）、`docs/adapters/automations-fields.md`（字段基线）
**片 2 任务书**：`docs/SPEC-M1-片2.md`（含八条固化规矩与四项机器检查验收标准）

---

## 0. 取用方式

```bash
git -C "D:/5-Project/orca-ops" worktree add --detach "$TEMP/orca-ops-slice2-review" d5cb212
cd "$TEMP/orca-ops-slice2-review"
uv sync
```

**不要**动主仓库或别人的工作区；**不要** `git commit/push/merge/切分支`；
**不要**读 Orca 内部数据库；**不访问外部网络**；**不要整包 dump 任何 `--json`**。

## 1. 报告必须写进文件

**完整报告写到 `$TEMP/orca-ops-slice2-review/docs/reviews/slice2-review.md`**（不要提交），
最终消息只放四段摘要 + 该路径 + pytest 真实输出。每条结论标 `CONFIRMED` / `UNVERIFIED` / `UNKNOWN`。

## 2. 秘书办已独立复验通过的项（**直接采信为前提，不要重复跑**）

- 干净副本 `uv run pytest` → **112 passed**
- **A02 口径**：3 个 `fired` 中 2 个有启动证据 → `n=2 d=3`；`skipped_precheck` / `missed` / pending **不进分母**
- **A04 口径**：PASS/FAIL/NOT_RUN 三条 fired + 一条 pending → `n=1 d=3 not_run_count=1`（pending 被正确排除）
- **谓词只读元数据**：记录里带 `body` 字段时，判定输出**不含该正文哨兵**
- **散文断言 lint 真的会红**：注入一条断言文档散文句子的测试后，`test_slice2_prose_assertion_lint` **如期失败**
- **Unicode 拒绝**：U+200B / U+202E / U+00AD / U+0001 注入 `metrics.toml` 的文本字段 → 全部被拒，
  不回显原值、不建台账（中文与现有 `owner` 值仍合法）
- **外部文本边界**：140 字符的 `name` / `workspaceDisplayName` → 截到 **128** 且带截断标记；
  unknown 子键被丢弃；run 投影中 BODY / TITLE / precheck-stdout 三个哨兵**零命中**
- **F12 端点**：`23:59:59` 计入分母，**恰好等于 end 的 `00:00:00` 被排除**（左闭右开）
- **A02/A04 的指标定义**含基线 §6 要求的全套记录项（definition/source_fields/evidence_index/window/timezone/
  inclusion_rule/missing_rule/minimum_sample/threshold/owner 等）
- **回归**：五个哨兵泄漏扫描 **0 命中**、`doctor` 不改台账、报告首行 `ops_run_freshness`、
  基线附件 blob 哈希仍 `cfe795f9c5b49991`、`49c7322` 未被改写

## 3. 本轮要查的

### R1. A02 / A04 与验收谓词的实现真实性

| | 必须独立验证 |
|---|---|
| **A02** | 分母只含 `fired`；启动证据取 `startedAt`/`dispatchedAt`/`launchedAt`；**只有 `fired` 的启动证据缺失**时是否仍进分母（应有）；`skipped_precheck`/`missed`/pending 确实不进 |
| **A04** | 分母只含**已到期**应交付结果；`NOT_RUN`/`BLOCKED` 不计分子但**必须显式出现**；谓词只引用已采集元数据字段；判定 `note` **不回填被检查字段原值** |
| **谓词** | method 集合是否**封闭**（不得有任意表达式/可执行配置）；`on_missing_field` 行为；配置非法时**无台账副作用** |
| **指标定义** | A02/A04 的定义与实现口径**一致**（含 `inclusion_rule` 描述的分母纳排规则真的被代码实现） |

### R2. 机器检查验收（这是本片的核心交付物，请重点查）

| # | 验收项 | 请独立验证 |
|---:|---|---|
| 验收 1 | **散文断言 lint** | ①自己注入一条散文断言，确认它会红；②检查 lint 的覆盖范围：断言文档时用了不同写法（`Path(...).read_text()` 之外的方式、把文档读进列表、函数参数传入）会不会被漏掉；③确认它**不误伤**对标识符/字段名的合法断言 |
| 验收 2/3 | **守卫自证清单** | `docs/m1-slice2.md` 的清单里每一项：自证是否**真的能抓到**对应的变异；自证是否**不依赖人工改源码**（必须是常规 pytest 用例，打桩/注入式）；有没有清单里声称但实际不成立的项 |
| 验收 4 | 全部验收 | `uv run pytest` 全绿；doctor/report 不写台账；正文哨兵零命中 |

### R3. 主动找那四类错误的**同类**

1. 自由文本入参/配置/外部值无约束就落库或进报告（**注意：A02/A04 新增了文本字段，重点看新引入的面**）
2. 失败路径先产生副作用再校验（失败却留下文件或写入）
3. 静默兜底（`default=True`、`.get(...) or []`、异常被吞）把「没采到」当「没发生」
4. 只有文档散文保证、代码与文档不一致 —— 抽查 ADR 0009 与 `docs/m1-slice2.md`、`docs/m1-slice1.md` 的每条声称

### R4. 片 3 待办清单

核对片 1 遗留的七条待办（Unicode 口径、F12 端点、外部文本边界、allowlist 逐子对象变异、
采集尝试保留策略、文档对齐、minimum_sample）中，哪些**本片已真正解决**、哪些仍待办，
并整理出可直接执行的片 3 清单。

## 5. 结论要求

明确给出三选一：

- **「无阻止收口的问题」** —— 附片 3 待办清单；
- **「存在阻止收口的问题，建议继续修」** —— 逐条「现象 → 实际 → 证据」；
- **「存在阻止收口的问题，但建议带风险收口」** —— 写明**风险是什么、片 3 如何兜住**。

不要为风格、命名、注释提意见。
