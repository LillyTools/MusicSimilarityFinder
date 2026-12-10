@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "MICROMAMBA_EXE=%CD%\.tools\micromamba.exe"
set "MICROMAMBA_ROOT_PREFIX=%CD%\.mamba"
set "OPENCL_ENV=%CD%\.venv-opencl"

if not exist "%OPENCL_ENV%\python.exe" (
    echo [ERROR] The OpenCL environment does not exist.
    echo Run install_opencl.bat first.
    pause
    exit /b 1
)
if not exist "%MICROMAMBA_EXE%" (
    echo [ERROR] micromamba was not found.
    echo Run install_opencl.bat to repair the environment.
    pause
    exit /b 1
)

echo Repairing the Conda-managed Qt/PySide6 runtime...
"%OPENCL_ENV%\python.exe" -m pip uninstall -y PySide6 PySide6-Essentials PySide6-Addons shiboken6
if errorlevel 1 goto OPENCL_UPDATE_ERROR

"%MICROMAMBA_EXE%" install --yes --force-reinstall --root-prefix "%MICROMAMBA_ROOT_PREFIX%" --prefix "%OPENCL_ENV%" --channel conda-forge pyside6
if errorlevel 1 goto OPENCL_UPDATE_ERROR

echo.
echo Updating application-only packages.
echo Conda-managed Qt, NumPy, PyOpenCL, and PyVkFFT remain Conda-managed.
"%OPENCL_ENV%\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto OPENCL_UPDATE_ERROR
"%OPENCL_ENV%\python.exe" -m pip install --upgrade --only-binary=av -r requirements-opencl.txt
if errorlevel 1 goto OPENCL_UPDATE_ERROR

echo.
echo Verifying Qt and OpenCL imports...
"%OPENCL_ENV%\python.exe" -c "import PySide6, shiboken6, pyopencl as cl, pyvkfft; from PySide6.QtGui import QIcon; from PySide6.QtWidgets import QApplication; print('PySide6:', PySide6.__version__); print('Qt GUI: ready'); print('Shiboken:', shiboken6.__version__); print('PyOpenCL:', cl.VERSION_TEXT); print('PyVkFFT: ready')"
if errorlevel 1 goto OPENCL_UPDATE_ERROR

echo.
echo OpenCL environment updated successfully.
pause
exit /b 0

:OPENCL_UPDATE_ERROR
echo.
echo [ERROR] OpenCL environment update/verification failed.
echo Run install_opencl.bat to repair the environment.
pause
exit /b 1
