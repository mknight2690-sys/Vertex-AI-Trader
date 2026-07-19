@echo off
chcp 65001 >nul
setlocal

title VERTEX AI Trader - Stop

echo ================================================
echo   VERTEX AI TRADER - Stopping...
echo ================================================
echo.

powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_vertex_helper.ps1"

endlocal
pause
