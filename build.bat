@echo off
where conda >nul 2>nul
if %ERRORLEVEL%==0 (
  conda run -n directp2p pyinstaller --onefile --noconfirm --name DirectP2P --paths . src\main.py
) else (
  ".venv\Scripts\python.exe" -m PyInstaller --onefile --noconfirm --name DirectP2P --paths . src\main.py
)
