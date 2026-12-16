@echo off
cd /d "%~dp0"
python -B start.py --install-only && python -B training.py --episodes 3 --speed 1
echo Press any key to close this window.
pause >nul
