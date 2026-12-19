# ADR 0002: Field projection at the Orca adapter boundary

- 背景：M0 §3.4 记录 CLI JSON 可能包含助手正文、提示词、Automation 标题和运行输出正文。
- 决定：在 `adapters/orca_cli.py` 的解析边界为 automation、run 及每个嵌套对象分别执行显式字段白名单；只将投影结果交给存储层。`precheckResult` 仅保留退出码、超时标志和耗时；`outputSnapshot` 排除 content；关联会话标识仅存哈希引用。
- 依据：遵守 P1、P2、P5、P6 与证据最小化；存储层不接触原始 JSON。
- 决定人：orca-ops 开发部（受派实现）。
- 时间：2026-12-19（Asia/Shanghai）。
- 适用范围：`orca automations list` 与 `orca automations runs --id` 的元数据采集。
- 被否方案：整包落盘后再删字段；基于字段名黑名单透传剩余字段。
