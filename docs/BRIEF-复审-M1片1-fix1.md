# 独立复审任务书：M1 片 1 修复提交 `fb2c7bd`（只读，回归 + 实现真实性）

**被审提交**：`fb2c7bd`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix1`），基线 `49c7322` 是它的父
**仓库**：`D:\5-Project\orca-ops`
**基线规范**：`docs/baseline/`（正文 + 附件 A–D）
**上一轮修复清单**：`docs/FIX-M1片1-第1轮.md`（F1–F14）

---

## 0. 取用方式

```bash
git -C "D:/5-Project/orca-ops" worktree add --detach "$TEMP/orca-ops-recheck" fb2c7bd
cd "$TEMP/orca-ops-recheck"
uv sync
```

**不要**动主仓库、不要动别人的工作区；**不要** `git commit/push/merge/切分支`；
**不要**读 Orca 内部数据库；**不访问外部网络**；**不要整包 dump 任何 `--json`**。

## 1. 背景：这一轮修了什么，为什么需要复审

上一轮三方复核（秘书办独立复验 + 安全部 + 安全专项 worker + QA worker）在 `49c7322` 上共提出 14 项，
本轮声称全部修完（`fb2c7bd`，10 个文件 +437/-55）。**新增代码量不小**，所以这轮的重点是：

1. **F1–F14 是否真的实现了**（不是只在文档里声称）
2. **修复有没有引入回归**
3. **新代码有没有重蹈上一轮被抓出来的同一类错误**

## 2. 秘书办已独立复验通过的项（**直接采信为前提，不要重复跑**）

- **F12 反例**：同一台账 `--window "2026-12-19 Asia/Shanghai"` → n=1 d=2；
  `"2026-12-20 Asia/Shanghai"` 与 `"2020-01-01 Asia/Shanghai"` → n=None d=0 status=N/A → 窗口已真正参与筛选
- **F13 反例**：`collection_complete=False` → 全部 `unknown`；`collection_complete=True` → 全部 `missed`
- **F1**：`--window "机密正文-ABC123"` → `invalid window identifier`，exit 2，未创建 data/
- **F2/F3**：非法 start/end → `timestamp is not a valid ISO time`，exit 2，不回显原值、不留文件
- **F6**：A01 定义含 formula/version/definition/source_fields/evidence_index/window/timezone/
  inclusion_rule/missing_rule/minimum_sample/threshold/owner
- **F7/F8**：指标结果 exclusions=2、evidence_refs=3
- **F9**：`usage` 内 providerSessionId/attribution 已进白名单并哈希
- **泄漏扫描**：台账三表对四个哨兵零命中；doctor 不改台账；报告首行 `ops_run_freshness`
- **git 完整性**：`49c7322` 未被改写；`docs/baseline/` 未改动，附件 blob 哈希仍 `cfe795f9c5b49991`

## 3. 一条已知的测试缺陷（**不要写进你的结论**，另有人在修）

`pytest` 在干净检出下是 **1 failed, 25 passed**：失败的是
`test_f10_report_model_is_structural_and_markdown_subset_is_clear`，
它断言 `docs/m1-slice1.md` 含某句**英文原文**，而文档写的是中文同义句 —— 这是**测试脆断言**，
秘书办已判定为测试缺陷并在单独一轮修。**F10 的实质要求（文档写明 model 只多结构字段）已满足。**
你只需独立判断 F10 的**实质**是否成立（`model` 是否只多结构字段、是否可能承载正文），不要重复报这条脆断言。

## 4. 你要查的（按优先级）

### R1. F1–F14 的实现真实性（逐项，不要抽样）

对 F1–F14 **每一项**，独立判定「代码里是否真的实现了、测试是否真的覆盖了」，
并指出**只有文档声称、代码没做**的地方。
重点：
- **F5 跟页**：`collect_runs` 是否真用 `--cursor` 跟到底？循环终止条件会不会死循环或漏页？
  跟页后 `pages_fetched` 是否为真实页数？去重是否有效？
- **F4 trigger 归一化**：未识别 trigger 是否真的**不把原值落库**？长度/字符集约束是什么？
  异常文本是否真的不回显原值？
- **F9 哈希**：`usage` 内两个字段是否哈希、顶层路径是否仍存在（会不会造成重复/歧义字段名）？
- **F12/F13 的 CLI 接线**：`collection_complete` 真的从适配器传到 CLI 再到 reconciler 吗？
  有没有别的路径绕过（`evaluate` 直接吃台账时，采集截断信息还在不在）？

### R2. 回归检查（本轮必须仍然成立）

逐项独立复跑，贴真实输出：
- 逐对象字段白名单仍生效（正文哨兵不落盘）
- `unknown` 不被折成 0
- 分母为 0 → `N/A`，不显示 0 或 100%
- `doctor` 不改台账（用你自己的方法验，别只比一个文件）
- manual 运行不进 scheduled A01 的分子与分母，且在报告里可见
- 报告首行仍是 `ops_run_freshness`
- `docs/baseline/` 未被改动；`49c7322` 未被改写
- 幂等：同一批采集跑两次不重复计数

### R3. 新代码是否重蹈上一轮的同一类错误

上一轮被抓到的四类问题，请**主动找同类**：
1. **自由文本入参无校验就落库/进报告** → 找还有哪些入参、配置项、异常文本会带自由文本进台账或报告
2. **失败路径先产生副作用再校验** → 找还有哪些命令会在失败时留下文件或写入
3. **静默兜底**（`default=True`、`.get(...) or []`、异常被吞）导致把「没采到」当「没发生」
4. **只有文档散文保证、代码与文档不一致** → 抽查 ADR 0004 与 `docs/m1-slice1.md` 的每条声称，
   逐条回到代码里核对

### R4. 测试质量

- 新增的 13 个测试（F1–F14 一项一个）是否**真的能失败**？挑 3 个做变异检验：
  把被测行为改坏（或临时改断言），确认测试会红；然后**还原**（你不得留下任何改动）。
- 有没有测试只是断言"文档里有某句话"这类脆断言？（同类排查，另有人在修 F10 那条）

## 5. 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。

**重要：报告必须同时写进文件。** Orca 对 worker 的 transcript 与 `lastAssistantMessage` 都有长度截断
（实测 200 字符与若干千字符处被 `… (truncated)` 截掉），只发在最终消息里会**丢内容**——
上一轮复审的四段报告就是这样丢了 B/C/D 三段。
请把**完整报告**写到 `docs/reviews/<你的分支或主题>.md`（在你的临时工作区里写，不要提交），
最终消息里只放四段摘要 + 该文件路径。

### 复验时若发现报告会被截断的迹象

若你看到自己某条结论只写了一半，照上条写进文件即可，不要试图在消息里补全。

四段：**A. 必须修正** / **B. 应当补充** / **C. 无异议项确认** / **D. 遗留 UNKNOWN**，
每条标 `CONFIRMED`（你实际取证）/ `UNVERIFIED` / `UNKNOWN`。
附 `uv run pytest` 的真实输出。

发现问题只报现象与证据，**不要改代码**；变异检验做完必须还原干净
（收尾请贴 `git status --short` 证明工作区无改动）。
