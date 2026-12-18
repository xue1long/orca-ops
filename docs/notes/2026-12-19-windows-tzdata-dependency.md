# 决策：Windows 上必须引入 `tzdata` 依赖

**日期**：2026-12-19　**决定人**：研发秘书办　**状态**：已定
**背景**：M1 片 1 开发过程中，开发部要用 `zoneinfo.ZoneInfo` 在业务时区（Asia/Shanghai）生成 occurrence 槽位。

---

## 1. 触发事件与根因

开发部提出用 `ZoneInfo` 生成槽位后，我实测了本机两个解释器：

```text
# 仓库 venv（Python 3.12.13）
>>> from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')
ZoneInfoNotFoundError: No time zone found with key Asia/Shanghai

# 系统 Python 3.14.3
>>> from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')
Asia/Shanghai
```

进一步查明，系统 3.14 能用的原因是**它恰好装了 PyPI 的 `tzdata`**：

```text
tzdata file: C:\Users\HP\AppData\Local\Python\pythoncore-3.14-64\Lib\site-packages\tzdata\__init__.py
```

**根因**：Windows 不附带 IANA 时区数据库。`zoneinfo` 自 Python 3.9 起进入标准库，
但**在 Windows 上必须额外安装 `tzdata` 包**才能按名解析时区；
它不是 stdlib 自带的，也不是 Python 3.14 新增的内置内容。

所以"3.14 能用、3.12 不能用"这个表象与 Python 版本无关，
而是**那台解释器的 site-packages 里恰好有 tzdata**。

## 2. 决定

把 `tzdata` 加入 `pyproject.toml` 的 `dependencies`，版本 `>=2024.1`（本次实测装入 2026.6）。

## 3. 为什么不是别的做法

| 备选 | 否决理由 |
|---|---|
| 硬编码 `timezone(timedelta(hours=8))` | Asia/Shanghai 自 1991 年起无夏令时，近期是正确的；但它把时区知识写死，换一个带 DST 的时区就静默出错。**为省一个数据包的正确性，不划算。** |
| 不用时区，直接按 UTC 生成槽位 | 会让"每天 03:07"这类计划在非 UTC 时区错位，与 Orca 实际调度（Asia/Shanghai）对不上，occurrence 对账全错 |
| 把 Python 换成 3.14 | 与主人的 3.12 决策冲突；且 3.14 同样需要 tzdata，只是本机恰好装了 |
| 不引入依赖，要求 stdlib 自行解决 | Windows 上无解，等价于把 bug 留给部署环境 |

## 4. 这条依赖的性质与影响

- **`tzdata` 是纯数据包，不含可执行代码**，不引入第二个技术栈，与基线"Python 3.11+ 单栈"不冲突。
- 它是 **stdlib `zoneinfo` 在 Windows 上的官方补充**，不是"为了省事引入的第三方库"。
- 影响面：仅影响时区名解析。业务时区只有一个（Asia/Shanghai），但配置化后不排除增加。

## 5. 对任务书与规范的修订

M1 片 1 任务书第 1 条硬约束写的是"无第三方依赖"。该表述过严，
修订为：**除 stdlib 在 Windows 上必需的纯数据包（当前仅 `tzdata`）外，不引入第三方代码依赖。**

已同步开发部。
