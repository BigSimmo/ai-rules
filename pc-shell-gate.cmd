@echo off
rem Forced command for the Hermes Cloud SSH key (see docs/hermes-cloud-pc-shell-approval-spec.md).
"C:\Program Files\nodejs\node.exe" "%~dp0pc-shell-gate.mjs"
exit /b %ERRORLEVEL%
