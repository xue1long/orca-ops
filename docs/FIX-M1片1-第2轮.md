# 修复任务书：M1 片 1 第 2 轮（1 项测试缺陷）

**被修提交**：`fb2c7bd`（分支 `orca-ops-dev/m1-automation-a01-readonly-fix1`）——**不要改写它**
**工作区**：`C:/Users/HP/orca/workspaces/orca-ops/goosefish`（沿用）
**性质**：秘书办独立复验发现，**实现是对的，是测试写错了**

---

## F15：一条断言英文原文的脆测试，导致提交状态不是全绿

**现象**：`fb2c7bd` 在干净检出下 `uv run pytest` 的真实结果是 **1 failed, 25 passed**，不是自述的 26 passed：

```
FAILED tests/test_m1_slice.py::test_f10_report_model_is_structural_and_markdown_subset_is_clear
AssertionError: assert 'model is a superset of Markdown and adds only structural fields'
                in (ROOT / 'docs/m1-slice1.md').read_text(encoding='utf-8')
```

**根因（已确认）**：该测试断言 `docs/m1-slice1.md` 里**必须出现某句英文原文**
（`"model is a superset of Markdown and adds only structural fields"`），
而文档里写的是**中文同义句**：

> `report --json` 的 `model` 是 Markdown 的超集，只多纯结构字段（freshness、采集页数/截断标记、
> occurrence 计数、标识和引用）；没有正文、凭据或运行输出。

所以 F10 的**实质要求（文档必须写明 model 是 Markdown 的超集且只多结构字段）已经满足**，
不满足的是**测试去匹配一个字面量**。这类断言在任何一次正常改写措辞后都会假失败。

**要求**：

1. **保留 F10 的实质断言，但不要依赖散文措辞**。建议改成两条：
   - **行为断言（主）**：对 `_project_report_model` 传入含哨兵（如 `PRIVATE_BODY_SENTINEL`）与
     未知键的模型，断言投影结果**不含哨兵**、**只含已知的结构字段集合**
     （`as_of` / `freshness` / `metrics` / `occurrence_summary` / `additional_runs`），
     即"多带的只是结构字段"这一性质由**代码行为**保证，而不是由文档句子保证。
   - **文档断言（辅）**：断言文档**提到了这件事**，但用**语言无关**的判定
     （例如同时接受「超集」与「superset」两种写法），不要锁死整句英文。
2. 改完 `uv run pytest` 必须 **26 passed**（或更多），把真实输出贴进报告。
3. **顺手做一遍同类排查**：仓库里还有没有别的测试在断言**文档的字面量**或**措辞**？
   如果有，一并改成行为断言或语言无关判定，并在报告里列出改了什么。
   （秘书办已知的另一处：`docs/BRIEF-*` 与任务书里的回传机制文案，不属于测试断言，但你可以顺带确认没有别的脆断言。）
4. **不要**借机改动任何实现逻辑。本轮只改测试（以及必要的文档措辞对齐）。
5. 提交到**新分支**（如 `orca-ops-dev/m1-automation-a01-readonly-fix2`），**不改写 `fb2c7bd`**、不合并 main。

---

## 附：秘书办已独立复验通过的项（本轮不要动）

- `pytest` 25 passed（除本条外全绿）
- **F12 反例**：同一台账 `--window "2026-12-19 Asia/Shanghai"` → n=1 d=2；
  `--window "2026-12-20 Asia/Shanghai"` 与 `"2020-01-01 Asia/Shanghai"` → n=None d=0 status=N/A
  → 窗口已真正参与筛选 ✅
- **F13 反例**：`build_expected_occurrences(..., collection_complete=False)` → 全部 `unknown`；
  `collection_complete=True` → 全部 `missed` ✅
- **F1**：`--window "机密正文-ABC123"` → `invalid window identifier`，exit 2，**未创建 data/ 目录** ✅
- **F2/F3**：`--start bad-start` / `--end "机密正文-ENDXYZ"` → `timestamp is not a valid ISO time`，
  exit 2，**不回显原值、不留任何文件** ✅
- **F6**：A01 定义已含 formula/version/definition/source_fields/evidence_index/window/timezone/
  inclusion_rule/missing_rule/minimum_sample/threshold/owner ✅
- **F7/F8**：指标结果 exclusions=2、evidence_refs=3 ✅
- **F9**：`usage` 内 providerSessionId/attribution 已进白名单并哈希 ✅
- **泄漏扫描**：台账三表对 `PILOT-OK` / run title / `pause marker` / `机密正文` 四个哨兵**零命中** ✅
- **doctor**：运行前后台账哈希不变 ✅　**报告首行**：`ops_run_freshness | DQ01 100% (1/1) | ... | fresh` ✅
- **git 完整性**：`49c7322` 未被改写；`docs/baseline/` 未改动，附件 blob 哈希仍 `cfe795f9c5b49991` ✅

## 回传

你是 supervised worker：**最终消息就是报告**，Orca 自动送达。不要用 `orca orchestration reply`。
报告写：改了什么、测试真实输出、同类脆断言排查结果。
