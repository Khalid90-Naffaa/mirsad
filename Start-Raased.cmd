@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv-gemini\Scripts\python.exe" (
  echo Windows Python environment is missing. Run setup_windows.ps1 first.
  pause
  exit /b 1
)
echo Mirsad reads Gemini settings from .env.
echo Keep this window open. Press Ctrl+C to stop.
".venv-gemini\Scripts\python.exe" -B -m backend.serve
pause
