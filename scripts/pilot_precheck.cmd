@echo off
REM ============================================================
REM ORCA-OPS M1 pilot precheck
REM
REM Purpose: produce and control skipped_precheck occurrences so the
REM   M1 Expected Occurrence reconciler has real, reconcilable samples.
REM
REM Semantics (per Orca automations reference):
REM   exit code 0                  -> run continues
REM   any other exit / error / timeout -> run is skipped (skipped_precheck)
REM
REM Control: skipped while the marker file data\pilot\pause exists.
REM   Delete the marker to resume normal runs.
REM
REM IMPORTANT: this file MUST stay pure ASCII with CRLF line endings.
REM   Non-ASCII bytes in a .cmd are parsed under the console code page
REM   (GBK on this host) and silently corrupt REM lines, which turns
REM   words like Expected into attempted commands. Keep it ASCII-only.
REM ============================================================
setlocal
set "PAUSE_MARKER=%~dp0..\data\pilot\pause"
if exist "%PAUSE_MARKER%" (
  echo precheck: pause marker present -^> skipping this run
  exit /b 3
)
echo precheck: no pause marker -^> run continues
exit /b 0
