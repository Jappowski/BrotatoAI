@echo off
setlocal
cd /d "%~dp0"
set "BROTATOAI_WORKER=%~1"
if not defined BROTATOAI_WORKER set "BROTATOAI_WORKER=1"
python -B visualizer.py
if errorlevel 1 pause
