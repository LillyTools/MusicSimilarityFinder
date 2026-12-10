@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"

if not exist ".venv-opencl\python.exe" (
    echo [ERROR] The OpenCL environment has not been installed.
    echo Run install_opencl.bat first.
    pause
    exit /b 1
)

".venv-opencl\python.exe" -c "import pyopencl, pyvkfft; print('PyOpenCL:', pyopencl.VERSION_TEXT); print('VkFFT OpenCL backend: ready')" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PyOpenCL or PyVkFFT is missing from .venv-opencl.
    echo Run install_opencl.bat to repair the environment.
    pause
    exit /b 1
)

".venv-opencl\python.exe" app.py
if errorlevel 1 (
    echo.
    echo [ERROR] Music Similarity Finder (OpenCL) exited with an error.
    pause
    exit /b 1
)
exit /b 0
