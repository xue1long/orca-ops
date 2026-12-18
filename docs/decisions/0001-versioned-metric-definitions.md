# ADR 0001: Versioned TOML metric definitions

- 背景：M1 需要固定 A01 与 DQ01 口径，同时为后续指标保留扩展点。
- 决定：指标 ID、公式、定义版本、窗口、缺失规则与最低样本量放在 `config/metrics.toml`，实现只执行本片支持的 A01。
- 依据：基线 §3.2 将指标定义与结果归属版本化配置；TOML 可由 Python 3.12 标准库解析并可审阅差异。
- 决定人：orca-ops 开发部（受派实现）。
- 时间：2026-12-19（Asia/Shanghai）。
- 适用范围：M1 slice 1 的 A01、DQ01 定义及后续指标配置结构。
- 被否方案：将指标公式硬编码在 evaluator；配置任意表达式并动态执行。
