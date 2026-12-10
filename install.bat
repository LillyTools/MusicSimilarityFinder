@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo ============================================
echo   Music Similarity Finder - Install
echo ============================================
echo.

if not exist ".venv\Scripts\python.exe" (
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
        echo Install Python 3.11 or newer and enable the Python Launcher or PATH.
        echo https://www.python.org/downloads/windows/
        echo.
        pause
        exit /b 1
    )

    echo [1/3] Creating the virtual environment...
    %PY_LAUNCHER% -m venv ".venv"
    if errorlevel 1 goto VENV_ERROR
)

".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] The existing .venv uses Python older than 3.11.
    echo Delete the .venv folder and run install.bat again with Python 3.11+.
    pause
    exit /b 1
)

echo [2/3] Updating pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto INSTALL_ERROR

echo [3/3] Installing required libraries...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto INSTALL_ERROR

echo.
echo Installation completed. Start the application with run.bat.
pause
exit /b 0

:VENV_ERROR
echo [ERROR] Could not create the Python virtual environment.
pause
exit /b 1

:INSTALL_ERROR
echo [ERROR] Required library installation failed.
echo Check your internet connection and Python installation.
pause
exit /b 1
