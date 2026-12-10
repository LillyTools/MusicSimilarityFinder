@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"

echo ============================================
echo   Music Similarity Finder
echo ============================================
echo.

if exist ".venv\Scripts\python.exe" (
    set "VENV_PY=.venv\Scripts\python.exe"
    goto CHECK_VENV
)

set "PY_LAUNCHER="
where py >nul 2>nul
if not errorlevel 1 (
    py -3.13 --version >nul 2>nul
    if not errorlevel 1 set "PY_LAUNCHER=py -3.13"
    if not defined PY_LAUNCHER (
        py -3.12 --version >nul 2>nul
        if not errorlevel 1 set "PY_LAUNCHER=py -3.12"
    )
    if not defined PY_LAUNCHER (
        py -3.11 --version >nul 2>nul
        if not errorlevel 1 set "PY_LAUNCHER=py -3.11"
    )
)

if not defined PY_LAUNCHER (
    where python >nul 2>nul
    if not errorlevel 1 (
        python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
        if not errorlevel 1 set "PY_LAUNCHER=python"
    )
)

if not defined PY_LAUNCHER (
    echo [ERROR] Python 3.11 or newer was not found.
    echo Install Python 3.11, 3.12, or 3.13 from:
    echo https://www.python.org/downloads/windows/
    echo Enable the Python Launcher or add Python to PATH, then run this file again.
    echo.
    pause
    exit /b 1
)

echo [1/3] Creating the local virtual environment...
%PY_LAUNCHER% -m venv ".venv"
if errorlevel 1 goto VENV_ERROR
set "VENV_PY=.venv\Scripts\python.exe"

:CHECK_VENV
".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] The existing .venv uses Python older than 3.11.
    echo Delete the .venv folder and run run.bat again after installing Python 3.11+.
    pause
    exit /b 1
)

echo [2/3] Installing or checking required libraries...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto INSTALL_ERROR

echo.
echo [3/3] Starting Music Similarity Finder...
".venv\Scripts\python.exe" app.py
if errorlevel 1 (
    echo.
    echo [ERROR] The application exited with an error.
    pause
    exit /b 1
)
exit /b 0

:VENV_ERROR
echo [ERROR] Could not create the Python virtual environment.
echo Check that Python 3.11+ is installed and available.
pause
exit /b 1

:INSTALL_ERROR
echo [ERROR] Required library installation failed.
echo Check your internet connection, proxy settings, and Python installation.
pause
exit /b 1
