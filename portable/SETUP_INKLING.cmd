@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_inkling.ps1" %*
pause
