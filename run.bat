@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] The application environment has not been installed.
    echo Run install.bat once to create the environment and install libraries.
    echo.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" app.py
if errorlevel 1 (
    echo.
    echo [ERROR] Music Similarity Finder exited with an error.
    pause
    exit /b 1
)
exit /b 0
