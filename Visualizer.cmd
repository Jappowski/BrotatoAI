@echo off
cd /d "%~dp0"
python -B start.py --install-only && python -B visualizer.py
if errorlevel 1 (
    echo Press any key to close this window.
    pause >nul
    exit /b 1
)
