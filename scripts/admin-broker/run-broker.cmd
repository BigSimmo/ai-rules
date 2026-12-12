@echo off
rem Admin helper: the elevated scheduled task AgentAdminBroker runs this copy, from admin-only
rem C:\ProgramData\AgentAdminBroker, through "cmd.exe /d" (no AutoRun). Josh, 12 Dec 2026 (#313 review).
rem The task runs as Josh's account, so it inherits his user environment, which agents can set. Clear every
rem variable that makes node load code or files before admin.mjs runs, then start the copied node.exe by
rem absolute path. admin.mjs refuses to run if a NODE_ or OPENSSL_ variable is still set.
rem No "for /f" here: its inner cmd.exe would run the user's AutoRun setting.
setlocal
set "NODE_OPTIONS="
set "NODE_PATH="
set "NODE_REPL_EXTERNAL_MODULE="
set "NODE_COMPILE_CACHE="
set "NODE_ICU_DATA="
set "NODE_EXTRA_CA_CERTS="
set "NODE_REDIRECT_WARNINGS="
set "NODE_V8_COVERAGE="
set "NODE_CHANNEL_FD="
set "NODE_CHANNEL_SERIALIZATION_MODE="
set "NODE_UNIQUE_ID="
set "NODE_PRESERVE_SYMLINKS="
set "NODE_PRESERVE_SYMLINKS_MAIN="
set "NODE_DEBUG="
set "NODE_DEBUG_NATIVE="
set "NODE_PENDING_DEPRECATION="
set "NODE_TLS_REJECT_UNAUTHORIZED="
set "NODE_USE_ENV_PROXY="
set "NODE_SKIP_PLATFORM_CHECK="
set "NODE_NO_WARNINGS="
set "NODE_DISABLE_COLORS="
set "NODE_TEST_CONTEXT="
set "OPENSSL_CONF="
set "OPENSSL_MODULES="
set "OPENSSL_ENGINES="
set "OPENSSL_ia32cap="
"%~dp0node.exe" "%~dp0scripts\admin-broker\admin.mjs" run-approved
exit /b %ERRORLEVEL%
