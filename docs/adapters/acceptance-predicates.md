# 验收谓词设计（M1 片 2 的前置裁定）

> 状态：`PROPOSED`（研发秘书办裁定，开发部实现时以此为准；有异议须指出依据，不默默改口径）
> 日期：2026-12-19
> 依据：基线正文 §3.2（数据所有权）、§6（A04 口径）、§3.3 第 7 条（隐私默认）、§1.2 第 2 条（不伪造证据）

---

## 0. 要解决的问题

A04「结果验证通过率」= 满足验收条件的结果数 / **已到期**应交付结果数。

但基线同时要求：台账**不存正文**，采集**默认 metadata-only**。
于是问题变成：**不存正文，怎么判定"满足验收条件"？**

## 1. 裁定

**验收条件以「版本化配置里的谓词声明」形式存在，判定只对已采集的元数据字段求值。**

即：验收条款不是由 orca-ops 临时发明，而是**引用**已有的验收来源（基线 §3.2：
「结果与验收 | 现有 Brief / Spec / 任务验收条款 | 引用、版本、验收条件，不另写需求」）。
MVP 阶段没有既有 Brief/Spec，因此试点自动化的验收条款就是**显式声明在版本化配置里的元数据谓词**。

### 1.1 谓词声明的结构（放 `config/metrics.toml` 或独立 `config/acceptance.toml`）

```toml
[[acceptance]]
  id = "AC-PILOT-01"
  version = 1
  applies_to = { automation_id = "a87c384f-8137-4c31-bac7-71e76963b2de" }
  checks = [
    { id = "c1", method = "field_eq", field = "status",          value = "completed" },
    { id = "c2", method = "field_eq", field = "truncated",       value = false },
    { id = "c3", method = "field_falsy", field = "error" },
    { id = "c4", method = "field_eq", field = "precheck_exit",  value = 0 }
  ]
  on_missing_field = "NOT_RUN"
```

**允许的 method 集合（封闭，不允许任意表达式）**：

| method | 语义 |
|---|---|
| `field_eq` | 字段值等于给定值 |
| `field_falsy` | 字段为空/false/null |
| `field_truthy` | 字段非空/非 false |
| `field_in` | 字段值在给定集合内 |

**不允许**：任意表达式求值、读取正文、从外部拉取、任何形式的代码执行。
理由：谓词会随台账落库并影响指标，任意表达式等于把"可执行配置"引入只读计算路径，
违反基线 §3.3 第 6 条与最小充分原则。

### 1.2 判定结果的结构

落库字段（对齐附件 A.4 的 `Verification.checks[]` 与 `verdict` 语义）：

```json
{
  "check_id": "c2",
  "method": "field_eq",
  "result": "PASS | FAIL | BLOCKED | NOT_RUN",
  "evidence_refs": ["run:<run_id>"],
  "note": ""            // 只放结构性说明，不放被检查的原始值
}
```

`note` **不得回填被检查字段的原始值**（例如不得写 "outputSnapshot.content=PILOT-OK"），
只写结构性说明（如 "字段 truncated 缺失"）。

### 1.3 判定规则

| 情况 | 结论 |
|---|---|
| 全部 check = PASS | `PASS` |
| 任一 check = FAIL | `FAIL` |
| 任一 check = BLOCKED | `BLOCKED` |
| 字段缺失、无法判定 | `NOT_RUN`（**不得**判 FAIL，也**不得**判 PASS） |
| 无任何检查可执行 | `NOT_RUN` |

`NOT_RUN` 与 `BLOCKED` 都**不计入** A04 分子；两者都**不计入**"失败"，
但必须**显式出现在报告里**（基线 §7：每个数字要带 unknown 与排除数）。

### 1.4 分母口径

- 分母 = **已到期**应交付结果数（基线 §6 原文："到期为准，未到期 pending 不计分母"）。
- 未到期的不进分母，但要在报告里显示为 pending 数。
- 分母为 0 → `N/A`（不显示 0，不显示 100%）。

## 2. 与 A02/A06 的区别（别混用）

| 指标 | 判定依据 | 谁判定 |
|---|---|---|
| A02 启动成功率 | 有无启动证据（`startedAt`/`dispatchedAt` 存在） | 纯元数据，无谓词 |
| A04 结果验证通过率 | 验收谓词全部 PASS | 谓词求值 |
| A06 端到端成功率 | occurrence 级联合判定（触发+启动+执行+验收） | 联合，仍用同一套谓词 |

## 3. 边界

- 谓词只用于**试点与已声明的自动化**。不得把"谓词通过"等同于"业务成功"——
  基线 §1.2 第 2 条：Agent 自报 done 不构成业务成功。
- 谓词版本变更**必须版本化**（基线 §6：每个指标记录定义版本）。历史结果的判定结论
  要保留当时的谓词版本，不随配置改动而重写（除非显式重算并记录修订原因）。
- 任何真实交付物的人工验收，仍按基线 §5.2 的 R-12 与角色分离要求走；
  **谓词不能替代独立验证**。

## 4. 待 M3 澄清

本设计只覆盖"自动化运行结果"这一类。若将来把"人工修复的交付物"纳入 A04，
其验收条件必须引用真实 Brief/Spec 条款，且验证者与执行者角色分离 ——
那时谓词机制不适用，不得为了统一而强行套用。
