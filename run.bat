@echo off
setlocal
start "Capio Setup" powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup\bootstrap.ps1" -Mode reader
exit /b %errorlevel%
