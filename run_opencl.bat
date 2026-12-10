@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"

if not exist ".venv-opencl\python.exe" (
    echo [ERROR] The OpenCL environment has not been installed.
    echo Run install_opencl.bat first.
    echo.
    pause
    exit /b 1
)

echo ============================================
echo   Music Similarity Finder - OpenCL
echo ============================================
echo.
echo Python: %CD%\.venv-opencl\python.exe
echo Checking Python packages and Qt DLL runtime...

".venv-opencl\python.exe" -c "import pyopencl, pyvkfft; print('PyOpenCL:', pyopencl.VERSION_TEXT); print('VkFFT OpenCL backend: ready')"
if errorlevel 1 goto DEPENDENCY_ERROR

".venv-opencl\python.exe" -c "import PySide6, shiboken6; from PySide6.QtGui import QIcon; from PySide6.QtWidgets import QApplication; print('PySide6:', PySide6.__version__); print('Qt GUI: ready')"
if errorlevel 1 goto QT_ERROR

echo.
echo Starting application...
echo.

".venv-opencl\python.exe" app.py
set "APP_EXIT_CODE=%ERRORLEVEL%"

echo.
if "%APP_EXIT_CODE%"=="0" (
    echo [INFO] The application exited normally. Exit code: 0
) else (
    echo [ERROR] The application exited with an error. Exit code: %APP_EXIT_CODE%
)
goto SHOW_LOG

:DEPENDENCY_ERROR
set "APP_EXIT_CODE=1"
echo.
echo [ERROR] PyOpenCL or PyVkFFT is missing or cannot load in .venv-opencl.
echo Run install_opencl.bat to repair the environment.
goto SHOW_LOG

:QT_ERROR
set "APP_EXIT_CODE=1"
echo.
echo [ERROR] PySide6 Qt DLLs could not be loaded.
echo Run install_opencl.bat to repair the Conda-managed Qt runtime.
goto SHOW_LOG

:SHOW_LOG
echo.
echo Application log:
echo %LOCALAPPDATA%\LillyTools\MusicSimilarityFinder\logs\application.log
echo.
echo This window will remain open so you can read the output.
pause
exit /b %APP_EXIT_CODE%
