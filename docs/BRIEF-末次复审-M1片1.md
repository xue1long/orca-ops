# 末次复审任务书：M1 垂直切片 1 @ `e7d78ac`（收口前最后一道）

**被审提交**：`e7d78ac`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix4`）
**祖先链**：`fc4fbb5` → `514116a` → `fb2c7bd` → `49c7322`
**基线规范**：`docs/baseline/`（正文 + 附件 A–D）
**历次修复清单**：`docs/FIX-M1片1-第1轮.md`（F1–F14）、`第2轮.md`（F15）、`第3轮.md`（G1–G6）、`第4轮.md`（H1–H5）

> 上一轮复审任务书：`D:\5-Project\orca-ops\docs\BRIEF-最终复审-M1片1.md`（**绝对路径**，含通用检查项 R2/R3/R4，请一并遵守）。

---

## 0. 取用方式

```bash
git -C "D:/5-Project/orca-ops" worktree add --detach "$TEMP/orca-ops-last-review" e7d78ac
cd "$TEMP/orca-ops-last-review"
uv sync
```

**不要**动主仓库或别人的工作区；**不要** `git commit/push/merge/切分支`；
**不要**读 Orca 内部数据库；**不访问外部网络**；**不要整包 dump 任何 `--json`**。

## 1. 报告必须写进文件（硬要求）

Orca 会截断长消息。**完整报告写到 `$TEMP/orca-ops-last-review/docs/reviews/last-review.md`**（不要提交），
最终消息只放四段摘要 + 该路径 + pytest 真实输出。
每条结论标 `CONFIRMED` / `UNVERIFIED` / `UNKNOWN`。

## 2. 秘书办已独立复验通过的项（**直接采信为前提，不要重复跑**）

- 干净副本 `uv run pytest` → **35 passed**
- **H1**：默认/无证据路径 → `[('unknown', None), ('unknown', None), ('unknown', None)]`（修复前是 `missed`）
- **H2 坏时区**：`orca-ops: plans.toml: invalid timezone; use an installed IANA timezone`，exit 2，
  **无 traceback、无注入值、无绝对路径、未创建台账**
- **H2 坏 rrule**：`orca-ops: plans.toml: invalid rrule; supported frequencies are HOURLY and DAILY`，未创建台账
- **F1/F2/F3 回归**：`invalid window identifier` / `timestamp is not a valid ISO time`，未创建 `data/`
- **F12 窗口隔离**：`2026-12-19 Asia/Shanghai` → n=1 d=2；`2026-12-22 Asia/Shanghai` → n=None d=0 N/A
- **泄漏扫描**：台账三表对 `PILOT-OK` / run title / `pause marker` / `机密正文` / `PRIVATE_TIMEZONE` 五个哨兵 **0 命中**
- `doctor` 不改台账（目录级哈希）；报告首行 `ops_run_freshness | DQ01 100% (1/1) | ... | fresh`
- `49c7322` 未被改写；`docs/baseline/` 未改动，附件 blob 哈希仍 `cfe795f9c5b49991`

## 3. 本轮要查的

### R1. H1–H5 的实现真实性（逐项）

| | 必须独立验证的命题 |
|---|---|
| **H1** | 无逐槽观测证据时 slot 只能是 `unknown`；旧的 automation 级开关**确实已移除或已不能**把无证据 slot 变成 `missed`；CLI 主路径行为未变 |
| **H2** | 配置语义校验**在打开可写数据库之前**完成；配置错误**不被 traceback 化**；错误消息不含配置值与绝对路径；**任何**异常类型都不会打印 traceback（不只那两类） |
| **H3** | G1 测试真的覆盖「旧完整 + 新截断 → 不同 slot 不同结论」的混合场景与缺省路径，断言具体到依据哪次观测 |
| **H4** | G1/G2 的主要断言已落在 **JSON model** 上；Markdown 只留一处集成检查；仓库里**没有别的**依赖散文措辞的语义断言 |
| **H5** | 标识字段约束真的生效；**边界矩阵**是否补齐（开发部自述此项未补边界矩阵测试，请判定是否构成收口阻塞——秘书办的判断是：若约束本身正确且有基本用例，边界矩阵可列为片 2 待办，不必阻塞收口，但请你独立验证约束没有漏洞，例如超长、含路径分隔符、含空白、前导符号、Unicode） |

### R2. 回归（贴真实输出）

F1–F15 与 G1–G6 是否仍然成立？特别是：逐对象字段白名单（正文哨兵不落盘）、`unknown` 不折 0、
分母 0 → `N/A`、manual 不进 scheduled A01、报告首行、幂等、基线未改动。

### R3. 主动找那四类错误的**同类**（沿用上一轮任务书 R3）

1. 自由文本入参/配置/外部值无约束就落库或进报告
2. 失败路径先产生副作用再校验（失败却留下文件或写入）
3. 静默兜底（`default=True`、`.get(...) or []`、异常被吞）把「没采到」当「没发生」
4. 只有文档散文保证、代码与文档不一致 —— 抽查 ADR 0004/0005/0006 与 `docs/m1-slice1.md` 的每条声称，逐条回代码核对

### R4. 测试质量

- 对 H1–H5 的新测试做**变异检验**：临时改坏被测行为，确认对应测试会红，然后**还原**
  （收尾贴 `git status --short` 证明工作区无改动）。
- 还有没有依赖散文措辞的脆断言？

## 4. 结论要求（这一条决定片 1 收不收口）

请明确给出结论之一：

- **「无阻止收口的问题」** —— 并列出你会带进片 2 的待办；或
- **「存在阻止收口的问题」** —— 逐条给出「现象 → 实际 → 证据」，每条须是你**亲自取证**的。

不要为风格、命名、注释提意见；只报**会阻止收口**的问题与**必须带进片 2**的待办。
