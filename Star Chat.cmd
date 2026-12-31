@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m star_chat --desktop %*
) else (
  python -m star_chat --desktop %*
)
if errorlevel 1 pause

