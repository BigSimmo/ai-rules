@echo off
rem Opens Josh's PC checklist window. Double-click to pick a waiting checklist, or pass a file:
rem   pc-checklist.cmd "C:\Users\joshs\pc-checklists\finish-setup.json"
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "%~dp0Show-PcChecklist.ps1" %*
