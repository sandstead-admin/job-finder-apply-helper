@echo off
rem Double-click this file to start the apply helper. It runs start-helper.ps1 with scripts allowed
rem for this one window only (Windows blocks PowerShell scripts by default), and keeps the window
rem open at the end so you can read any message.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-helper.ps1"
echo.
pause
