# 独立复核任务书（执行版）：M1 垂直切片 1 —— 测试与真实行为验证

> 这份是**执行说明**。完整的 30 条核查项在 **`D:\5-Project\orca-ops\docs\BRIEF-独立复核-M1片1.md`**（绝对路径，
> 在主仓库上，不在被审提交里），**必须先读完那份**再动手。

---

## 0. 被审对象与取用方式

- 被审提交：**`49c7322`**（分支 `orca-ops-dev/m1-automation-a01-readonly`），仓库 `D:\5-Project\orca-ops`
- 你**没有**参与实现。请在 `%TEMP%` 下另建**只读**工作区，避免污染任何既有目录：

```bash
git -C "D:/5-Project/orca-ops" worktree add --detach "$TEMP/orca-ops-qa-review" 49c7322
cd "$TEMP/orca-ops-qa-review"
uv sync
uv run pytest
```

- **不要**在 `D:\5-Project\orca-ops` 主目录或你自己的 Orca 工作区里改任何东西。
- **不要** `git commit` / `push` / `merge` / `checkout` 到别的分支。
- **不要**读 Orca 内部数据库（`orchestration.db`、`bot-items.sqlite`、`ai-vault/*.sqlite` 等）。
- **不访问外部网络**（`uv sync` 已在上面单独执行过一次，若它需要联网装包，用 `uv sync --offline` 或复用已缓存的包）。
- **不要整包 dump 任何 `--json`** —— 这正是你要验的纪律，你自己也要守。

## 1. 你的角色

你是**独立验证者**，不是实现者的帮手，也不是第二个实现者。
基线明确要求：**不得仅凭 Worker 自述认定任务通过**（秘书办纪律），也要求验证者与实现者角色分离。

因此：
- 先自己看代码和测试，**再**读 `docs/m1-slice1.md` 的自述，最后比对差异。
- 自述里说的每个数字，你都要**自己重跑一遍**确认，而不是引用。
- 发现问题**只报现象与证据，不要改代码**（修复由实现者做）。
- 你不是来"改进质量"的，**不要**给重构建议、不要重新设计接口。

## 2. 真实采集用的真源（只读）

两个真实 automation id：

| automation | id | 调度 |
|---|---|---|
| orca-ops-pilot-hourly | `a87c384f-8137-4c31-bac7-71e76963b2de` | FREQ=HOURLY;BYMINUTE=0，Asia/Shanghai |
| orca-ops-pilot-precheck | `897afe1e-0066-441c-a45f-c74d3a7382ce` | FREQ=DAILY;BYHOUR=3;BYMINUTE=7，Asia/Shanghai，带 precheck |

已存好的真实样本（不要重新造）：
- `C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\evidence\pilot.runs.P1.json`
- `C:\Users\HP\.orca\bots\bot-2\ORCA-OPS-M0\evidence\pilot.runs.P2.json`

## 3. 特别提醒：几处容易误判的地方

1. **不要被"窗口显示"骗了。** 报告按 `as_of` 取每个 metric_id 的**最新**一行。
   如果你自己先跑了不带 `--window` 的 `evaluate`，台账会多出一行 `window=configured UTC interval`，
   报告仍会显示最新那行 —— 这是**正确行为**，不是 bug。
2. **`A01 = 0/1` 未必是 bug。** 分母只计"已过 grace 的槽位"，未到期与 grace 期内槽位不进分母
   （这是秘书办裁定的口径，见 `docs/adapters/acceptance-predicates.md` 与实现者的 `docs/m1-slice1.md`）。
   但你要独立判断：**这个口径有没有被写进指标定义**（基线 §6 要求每个指标记录纳排规则）、
   **被排除的槽位数量有没有在报告里可见**（基线 §7 要求显示排除数）。
   这两处的实现方式由你独立判定，不要预设结论。
3. **`skipped_precheck` 不是采集缺口，`missed` 也不是。** 三者（fired / skipped_precheck / missed / unknown）
   必须分开，不能互相折叠。
4. **`doctor` 不写文件**这点，实现者声称"运行前后台账 SHA-256 相同"。你要自己用别的方式验，
   例如比对整个工作区目录的 mtime 快照，或在台账文件上比对 hash + inode 变化。

## 4. 回传方式（硬要求）

**回传方式（硬要求）**

你是 **supervised worker**：你的**最终消息本身就是报告**，Orca 会自动把它作为 worker report 送达研发秘书办。
**不要**使用 `orca orchestration reply` —— 那是 Bot 角色（安全部/架构部）的机制，
supervised worker 的 inbox 里没有那条消息，worker 也没有对应的消息 id，用了会卡住等一个永远不来的 id。
直接把你结论写进最终消息即可。
输出格式见 `D:\5-Project\orca-ops\docs\BRIEF-独立复核-M1片1.md` 第 3 节（A/B/C/D/E 五段，每条标 CONFIRMED / UNVERIFIED / UNKNOWN）。

若你中途卡住或某项无法判定：**不要跳过**，把该项写进 D 段「遗留 UNKNOWN」，
并说明卡在哪一步、需要什么才能判定。
