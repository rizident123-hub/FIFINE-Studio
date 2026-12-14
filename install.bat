@echo off
cd /d "%~dp0"
py -3 -m pip install --upgrade pip
py -3 -m pip install -r requirements.txt
if errorlevel 1 (echo Install failed. Check Python 3.10+ 64-bit. & pause & exit /b 1)
echo Installed. Run run.bat
pause
