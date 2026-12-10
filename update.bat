@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] The application environment does not exist.
    echo Run install.bat first.
    echo.
    pause
    exit /b 1
)

echo ============================================
echo   Music Similarity Finder - Update
echo ============================================
echo.
echo Updating pip and required libraries...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto UPDATE_ERROR

".venv\Scripts\python.exe" -m pip install --upgrade -r requirements.txt
if errorlevel 1 goto UPDATE_ERROR

echo.
echo Library update completed.
pause
exit /b 0

:UPDATE_ERROR
echo [ERROR] Library update failed.
echo Check your internet connection and Python installation.
pause
exit /b 1
