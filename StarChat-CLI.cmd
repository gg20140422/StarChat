@echo off
cd /d "%~dp0"
if exist "StarChat.exe" (
  "StarChat.exe" --cli %*
) else if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m star_chat --cli %*
) else (
  python -m star_chat --cli %*
)
if errorlevel 1 pause
