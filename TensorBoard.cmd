@echo off
cd /d "%~dp0"
".venv\Scripts\tensorboard.exe" --logdir runs\ppo --host 127.0.0.1 --port 6006
if errorlevel 1 pause
