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

".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,12) else 1)" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] The current .venv uses Python older than 3.12.
    echo Delete the .venv folder and run install.bat with Python 3.12+.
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

".venv\Scripts\python.exe" -m pip install --upgrade --only-binary=av -r requirements.txt
if errorlevel 1 goto UPDATE_ERROR

echo.
echo Library update completed.
pause
exit /b 0

:UPDATE_ERROR
echo [ERROR] Library update failed.
echo PyAV is configured to use a prebuilt wheel, so no C++ compiler should be needed.
echo Check Python 3.12+, Windows architecture, and your internet connection.
pause
exit /b 1
