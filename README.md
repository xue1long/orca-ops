# Orca Bot 运行质量与持续改进体系

**项目简称**：Orca BotOps · **项目代号**：orca-ops / ORCA-OPS-ARCH-001

**ORCA-OPS-ARCH-001 V1.3.1 · 自我运营与进化体系架构基线 · MVP 实现**

依据：基线正文 + 附件 A–D（用户 2026-12-18 对话签认，**未冻结**；开工已由主人于 2026-12-19 授权）。
基线原文见 `docs/baseline/`，字节级哈希见 `docs/baseline/BASELINE-SHA256.txt`。

---

## 这是什么

一套**只读优先**的运营观测与治理内核：把 Orca 原生的 Automation / Run / Dispatch / Worker 数据，
归一化为**可对账的 occurrence**，用确定性公式算出指标，写成一份只读 Markdown 报告。

不做：不建第二套调度器、不自建 Trace 引擎、不做 Dashboard、不做 LLM 漂移检测、不自动修复。

## 当前阶段

| 阶段 | 状态 | 说明 |
|---|---|---|
| M0 只读盘点 | ✅ 完成 | 能力与覆盖矩阵、来源与权限清单、版本固定值清单；17 条未决项 |
| M1 原生只读采集与对账 | 🔄 进行中 | 垂直切片推进，不先建全量模型 |
| M2 回填 / 基线 / Signal / Issue | ⏳ 未开始 | M1 有真实 occurrence 后启动 |
| M3 人工修复段 | ⏳ 未开始 | **延后**：状态机需要真实 Issue 流来验证 |
| M4 / X 系列 | 📦 附件 A 扩展 | 非 MVP 依赖，不排期 |

盘点报告与证据：`C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\`（Orca 侧记录，不入本仓）。

## 硬约束（不可由配置放宽）

1. **Orca 是唯一执行与状态真值**，本体系只存引用，不建第二套状态表。
2. **不伪造证据**：未观测记 `unknown`；Agent 自报 `done` 不构成业务成功。
3. **单写入入口**：台账只有一个写入入口 `orca-ops` CLI；Bot 只提建议，不直接写台账。
4. **写入边界技术化之前**：不实现 `OrcaWriteGateway`，不提供自动派发开关，**自动修复永不开放**。
5. **审批是记录不是闸门**：MVP 不校验派发、不授予任何 OS 或 Orca 权限。
6. **独立验证是角色分离**：验证者 ≠ 执行者，且不得复用执行会话。
7. **观察窗口闭合**：未过观察窗口不得 `CLOSED`；证据不足保持 `OBSERVING`。
8. **失败隔离**：插件或外部后端故障不得阻断 Orca 运行与核心只读计算。

## 隐私默认（metadata-only）

不采系统指令、消息正文、工具参数/结果、文件正文、记忆正文与凭据。
采集层**先做字段级投影再落盘**，禁止整包 dump `--json`（M0 教训：整包 dump 会把
`lastAssistantMessage` 等正文写进证据文件）。规则见 M0 报告 §3.4 P1–P8。

## 开发

```bash
uv venv --python 3.12 .venv      # 解释器由 uv 托管，3.12.13 已就位
uv run pytest                    # 测试
uv run orca-ops --help           # CLI
```

Python 锁定 **3.12**（主人 2026-12-18 决策；基线要求 3.11+；本机 3.14.3 过新不用）。
台账真值：**SQLite 单台账**（主人决策），不进 Git。

## 目录

```text
docs/baseline/     基线原文工作区副本 + SHA-256 固定清单
docs/decisions/    决策登记（每条含依据、决定人、时间、适用范围）
config/            版本化配置：sources / metrics / goals / policy 引用
adapters/          Orca 原生只读适配（字段级投影，白名单）
ops/               对账、计算、治理、报告（单一轻量模块）
data/              SQLite 台账（不进 Git）+ 受控证据引用
reports/           只读 Markdown 报告
tests/             合成 fixture、回归、负向用例
```
