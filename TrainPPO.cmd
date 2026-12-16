@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Create the training environment first. See README.md.
    pause >nul
    exit /b 1
)
".venv\Scripts\python.exe" -B start.py --install-only && ".venv\Scripts\python.exe" -B ppo.py %*
echo Press any key to close this window.
pause >nul
