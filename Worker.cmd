@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
    python -B clients.py 1
) else (
    python -B clients.py %*
)
if errorlevel 1 pause
