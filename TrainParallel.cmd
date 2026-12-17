@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Create the training environment first. See README.md.
    pause >nul
    exit /b 1
)
".venv\Scripts\python.exe" -B clients.py 1 2
if errorlevel 1 (
    pause >nul
    exit /b 1
)
echo In each client, set Options - Audio - On losing focus - Do nothing.
echo Start the same solo setup in each worker and press Ctrl+Shift+T in each first wave.
".venv\Scripts\python.exe" -B parallel.py %*
echo Press any key to close this window.
pause >nul
