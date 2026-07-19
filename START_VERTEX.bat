@echo off
chcp 65001 >nul
title VERTEX AI Trader - Launch

cd /d "%~dp0"

:: Force local demo / $40 test account (never auto-live).
set VERTEX_DEMO=1

echo ================================================
echo   VERTEX AI TRADER - DEMO MODE
echo   Starting equity: $40 test account
echo   Params: portfolio best (mirrored)
echo   Dashboard: http://127.0.0.1:18080
echo ================================================
echo.

:: Prefer helper-based process detection (command-line aware)
powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -Command ^
  "$p=Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*run_agent.py*' } | Select-Object -First 1; if ($p) { exit 1 } else { exit 0 }"
if %errorlevel% equ 1 (
  echo VERTEX is already running.
  echo Stop it first using STOP_VERTEX.bat
  pause
  exit /b 1
)

echo Starting agent + dashboard...
python run_agent.py

echo.
echo VERTEX exited with code %errorlevel%
pause
