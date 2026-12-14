\
@echo off
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11+ and enable "Add Python to PATH".
  pause
  exit /b 1
)
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --windowed --name "FIFINE Studio Ultimate 2" --collect-all PySide6 --collect-all sounddevice app.py
echo.
echo EXE output: dist\FIFINE Studio Ultimate 2\
pause
