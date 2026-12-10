@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist ".venv-opencl\python.exe" (
    echo [ERROR] The OpenCL environment does not exist.
    echo Run install_opencl.bat first.
    pause
    exit /b 1
)

echo Updating the application-only packages.
echo The Conda-managed NumPy, PyOpenCL, and PyVkFFT stack is left unchanged.
".venv-opencl\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto OPENCL_UPDATE_ERROR
".venv-opencl\python.exe" -m pip install --upgrade --only-binary=av PySide6-Essentials PySide6-Addons mutagen av send2trash
if errorlevel 1 goto OPENCL_UPDATE_ERROR

echo.
echo Application packages updated. OpenCL packages remain Conda-managed.
pause
exit /b 0

:OPENCL_UPDATE_ERROR
echo [ERROR] OpenCL environment application-package update failed.
pause
exit /b 1
