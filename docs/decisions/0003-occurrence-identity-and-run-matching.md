# ADR 0003: Occurrence identity and run matching

- 背景：同一 Automation 可有 scheduled、manual、retry 运行；人工触发不得污染计划触发率。
- 决定：Expected Occurrence 身份以 `(automation_id, schedule_revision, scheduled_at UTC)` 计算稳定哈希；实际 scheduled run 只通过 `trigger=scheduled` 且 `scheduledFor` 与该时区计划槽位转换后的 UTC 时间相等来连接。manual/retry 或不匹配当前计划的运行作为计划外 occurrence 保留，并排除在 scheduled A01 分子、分母外。
- 依据：基线 §3.3 幂等与 UTC 规则、附件 A.2 occurrence_kind 枚举及 M1 A01 的 `N_expected` 口径。
- 决定人：orca-ops 开发部（受派实现）。
- 时间：2026-12-19（Asia/Shanghai）。
- 适用范围：版本化计划的 occurrence 对账与 A01。
- 被否方案：以 run ID 作为计划 occurrence 身份；把所有 completed run 都计入计划分子。
