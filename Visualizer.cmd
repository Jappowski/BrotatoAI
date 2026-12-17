@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Create the training environment first. See README.md.
    pause >nul
    exit /b 1
)
".venv\Scripts\python.exe" -B dashboard.py
if errorlevel 1 pause
