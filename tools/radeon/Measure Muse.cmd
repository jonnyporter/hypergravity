@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0measure.ps1" %*
pause
