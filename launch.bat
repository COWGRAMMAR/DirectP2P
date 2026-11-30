@echo off
if not exist .env-active (
  echo Run setup first
  exit /b 1
)
set /p KIND=<.env-active
if "%KIND%"=="conda" (
  conda run -n directp2p python -m src.main
) else if "%KIND%"=="venv" (
  ".venv\Scripts\python.exe" -m src.main
) else (
  echo Unknown env marker: %KIND%
  exit /b 1
)
