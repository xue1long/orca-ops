@echo off
REM ============================================================
REM ORCA-OPS M1 试点 precheck
REM 用途：制造并控制 "skipped_precheck" 场景，使 M1 的
REM       Expected Occurrence 状态机有可对账的真实样本。
REM 语义（依据 Orca 官方 automations 参考）：
REM   退出码 0            -> 继续本次计划运行
REM   任何其他退出码/错误/超时 -> 本次运行被跳过，记为 skipped_precheck
REM 控制：存在标记文件 data\pilot\pause 时跳过；删除即恢复运行。
REM 注意：本脚本只读文件存在性，不读写任何项目内容。
REM ============================================================
setlocal
set "PAUSE_MARKER=%~dp0..\data\pilot\pause"
if exist "%PAUSE_MARKER%" (
  echo precheck: pause marker present -^> skip this run
  exit /b 3
)
echo precheck: no pause marker -^> run continues
exit /b 0
