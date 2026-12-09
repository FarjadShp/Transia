@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run "Install Transia.bat" first.
  pause
  exit /b 1
)
start "" .venv\Scripts\pythonw.exe -m transia
