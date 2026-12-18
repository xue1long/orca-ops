# 独立安全复核请求：M1 垂直切片 1（只读，不改实现）

**被审对象**：开发部在分支 `orca-ops-dev/m1-automation-a01-readonly` 的实现
**仓库**：`D:\5-Project\orca-ops`（Orca 项目 `a8611798-5951-4f53-8fc8-499175c4d141`）
**任务书**：`docs/SPEC-M1-片1.md`　**基线**：`docs/baseline/`（正文 + 附件 A–D）
**M0 盘点报告**：`C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\ORCA-OPS-M0-盘点报告_V1.0_2026-12-18.md`
**已备好的字段基线**：`docs/adapters/automations-fields.md`、`docs/adapters/acceptance-predicates.md`

## 0. 先说清楚哪些事我已查过，**不要重复发现**

上一轮你已提出并经我独立复验成立、本轮已并入报告的事实（直接引用，不必重查）：

1. 「未写 Orca 运行时数据目录」原声明不成立 —— Orca 运行时因我的正常 CLI 交互必然更新其 DB/WAL/索引/日志；已按实测重述（报告 §4.1）。
2. Hook 的 **wrapper 层可证明不阻断**（curl 输出丢弃 + 恒 `exit /b 0`），接收端与 `orca-agent-hook.exe` 行为仍 UNKNOWN。
3. 本机 Claude Code 权限位全开（`bypassPermissions` / `allowAllFiles` / `allowAllCommands` / `dangerousOperations=allow` / `disablePermissionChecks`）。
4. `windows-acl-grant.json` 不足以支撑"唯一写入身份"的技术结论。
5. 凭据面清单：凭据类文件只登记路径与风险类型，不读值。

**本轮请聚焦这份实现的**安全与隐私**面**。

## 0.1 被审提交与取用方式

- 被审提交：**`49c7322`**（分支 `orca-ops-dev/m1-automation-a01-readonly`）
- 取用：请在 `%TEMP%` 下另建**只读**工作区再看，避免污染任何既有目录：
  `git -C D:\5-Project\orca-ops worktree add --detach %TEMP%\orca-ops-sec-review 49c7322`
  然后 `cd` 进去 `uv sync` 后再检查。**不要**在 `D:\5-Project\orca-ops` 主目录里操作，
  **不要** checkout / commit / push / merge，**不要**动 `data/` 以外的任何文件。
- 若你想跑只读采集（`orca-ops collect`），它会在你那个临时工作区里建 `data/ledger.sqlite`，这是允许的；
  但**不要**去改 `config/plans.toml` 里的 automation id。

## 1. 硬性约束

- **只读复核**：不修改被审分支任何文件、不提交、不改配置、不装依赖、不创建 Automation。
- **不读 Orca 内部数据库**（`orchestration.db`、`bot-items.sqlite`、`ai-vault/*.sqlite` 等）。
- **不访问外部网络**。
- **不要打印任何密钥/令牌/凭据的值**（只报路径与风险类型）。
- **不要整包 dump 任何 `--json`**（你自己也要守这条纪律）。
- 采集可对着真实 automation id 跑（只读）：
  `a87c384f-8137-4c31-bac7-71e76963b2de`（hourly）、`897afe1e-0066-441c-a45f-c74d3a7382ce`（daily + precheck）。
  真实样本：`C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\evidence\pilot.runs.P1.json` / `pilot.runs.P2.json`。

## 2. 请独立判定并给证据的核查项

### S1. 采集层的隐私默认是否真的成立

| # | 核查 | 期望 |
|---:|---|---|
| S1.1 | `adapters/orca_cli.py` 的白名单是否**逐字段显式**（不是整包透传后删 key） | 读代码判断 |
| S1.2 | 嵌套对象 `runContext` / `usage` / `precheckResult` / `outputSnapshot` 是否**各有**白名单 | 同上 |
| S1.3 | `outputSnapshot.content`、`title`、`precheckResult.stdout`、`precheckResult.stderr` 是否**均未落盘** | 落盘数据 grep 无命中 |
| S1.4 | `usage.providerSessionId` / `usage.attribution` 这类**可关联标识**的处理是否妥当（应为 SHA-256 引用，不是原值） | 同上 |
| S1.5 | **报告是给人看的，泄漏面比台账更大**：报告里有没有任何渠道能带出正文（指标名、note 字段、异常回显、示例值） | 读 `ops/report.py` + 跑一次看真实输出 |

### S2. 配置面（配置会被版本化、会被别人读）

| # | 核查 | 期望 |
|---:|---|---|
| S2.1 | `config/plans.toml` / `metrics.toml` / `sources.toml` 里有没有写入任何自由文本正文、凭据、个人信息 | 读文件 |
| S2.2 | `config/` 里若引用了路径（如 precheck 命令、工作区路径），是否构成敏感信息外泄 | 判断并给出保留/脱敏建议 |
| S2.3 | 指标定义、验收谓词里有没有把**具体一次运行的取值**当成规则固化（会造成口径污染） | 判断 |

### S3. 写入边界与副作用

| # | 核查 | 期望 |
|---:|---|---|
| S3.1 | `orca-ops doctor` 是否**真的不写任何文件**（运行前后比对目录与台账 mtime） | 实测 |
| S3.2 | 除 `data/` 台账外，采集与计算过程是否在任何其他位置留痕（临时文件、缓存、shell 历史、终端输出） | 查 |
| S3.3 | 台账是否**只经单一入口**写入；有没有旁路写文件的代码路径 | 读代码 |
| S3.4 | 是否存在任何**执行外部命令**或**网络访问**的代码路径（precheck 除外——那是 Orca 侧机制，不是 orca-ops 的） | grep 判断 |
| S3.5 | 错误处理会不会把含路径、命令行、凭据的原始异常文本写进台账或报告 | 读代码 |

### S4. 与基线不变量的一致性

| # | 核查 | 期望 |
|---:|---|---|
| S4.1 | 是否**没有**实现自动修复、派发开关、`OrcaWriteGateway` 或任何写回 Orca 的路径 | 全仓 grep |
| S4.2 | 采集是否**只读** Orca 侧数据（没有对 Orca 内部数据的写操作） | 读代码 |
| S4.3 | `data/` 与 `*.sqlite` 是否被 `.gitignore` 覆盖、**确实未进 Git** | `git status --ignored` |
| S4.4 | 是否存在把「没采到」当成「没发生」的判断（`unknown` 被静默折叠成 0/失败） | 读 `ops/evaluator.py` |

## 3. 输出格式

**必须用 `orca orchestration reply --id <你的消息 id>` 回传**（这一条是硬要求：上一轮你把答案发在
自己 Home Chat 里、没用 reply 回传，Orca 记为"ended its turn without answering"，我只能自己去
`orca agent read` 里捞，流程绕了一圈。这次请直接回传。）

正文分四段：

- **A. 必须修正**（违反基线隐私默认或写入边界的）：「现象 → 实际 → 证据（文件:行 或 命令输出）」
- **B. 应当补充**（M1 片 2 会踩的安全项）
- **C. 无异议项确认**（你独立验证过且成立的）
- **D. 遗留 UNKNOWN / 需主人裁决**

每条结论标注 `CONFIRMED`（你实际取证）/ `UNVERIFIED`（依据实现者自述）/ `UNKNOWN`。

**不要**替实现者改代码，**不要**给重构建议，**不要**重新设计接口。发现问题只报现象与证据。
