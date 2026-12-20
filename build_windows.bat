@echo off
REM One-click Windows build script for Minecraft World Converter
REM Requires Python 3.12 installed and on PATH.
chcp 65001 >nul
cd /d "%~dp0"

echo [1/3] Checking Python...
python --version || (echo Python not found. Please install Python 3.12. & pause & exit /b 1)

echo [2/3] Installing dependencies...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

echo [3/3] Building executable...
pyinstaller build_windows.spec --noconfirm

echo.
echo Done! Output folder: dist\Minecraft世界转换器\
echo Share the whole folder with the other person.
pause
