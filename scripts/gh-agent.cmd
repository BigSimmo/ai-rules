@echo off
rem Run gh as bigsimmo-agents[bot]. See gh-agent.mjs.
node "%~dp0gh-agent.mjs" %*
exit /b %ERRORLEVEL%
