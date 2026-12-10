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

".venv-opencl\python.exe" -c "import pyopencl, pyvkfft; print('PyOpenCL:', pyopencl.VERSION_TEXT); print('VkFFT OpenCL backend: ready')" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PyOpenCL or PyVkFFT is missing from .venv-opencl.
    echo Run install_opencl.bat to repair the environment.
    echo.
    pause
    exit /b 1
)

echo ============================================
echo   Music Similarity Finder - OpenCL
echo ============================================
echo.
echo Python: %CD%\.venv-opencl\python.exe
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
echo.
echo Application log:
echo %LOCALAPPDATA%\LillyTools\MusicSimilarityFinder\logs\application.log
echo.
echo This window will remain open so you can read the output.
pause

exit /b %APP_EXIT_CODE%
