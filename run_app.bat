@echo off
title LoL Companion
cd /d "%~dp0"
call "%~dp0setup_env.bat" || (pause & exit /b 1)
".venv\Scripts\python.exe" app_gui.py
if errorlevel 1 pause
