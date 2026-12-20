@echo off
rem Run gh as bigsimmo-reviewer[bot]. See gh-reviewer.mjs.
node "%~dp0gh-reviewer.mjs" %*
exit /b %ERRORLEVEL%
