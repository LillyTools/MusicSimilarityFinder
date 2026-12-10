@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "TOOLS_DIR=%CD%\.tools"
set "MICROMAMBA_EXE=%TOOLS_DIR%\micromamba.exe"
set "MICROMAMBA_ROOT_PREFIX=%CD%\.mamba"
set "OPENCL_ENV=%CD%\.venv-opencl"

echo ============================================
echo   Music Similarity Finder - OpenCL GPU
echo ============================================
echo.
echo Creates a separate Python 3.14 environment.
echo Qt/PySide6, NumPy, PyOpenCL, and PyVkFFT are managed by conda-forge.
echo A working AMD or NVIDIA OpenCL driver (ICD) must already be installed.
echo.

if not exist "%TOOLS_DIR%" mkdir "%TOOLS_DIR%"
if not exist "%MICROMAMBA_EXE%" (
    echo [1/4] Downloading micromamba...
    curl.exe -L --fail "https://micro.mamba.pm/api/micromamba/win-64/latest" -o "%TOOLS_DIR%\micromamba.tar.bz2"
    if errorlevel 1 goto OPENCL_INSTALL_ERROR
    tar.exe -xf "%TOOLS_DIR%\micromamba.tar.bz2" -C "%TOOLS_DIR%"
    if errorlevel 1 goto OPENCL_INSTALL_ERROR
    if not exist "%TOOLS_DIR%\Library\bin\micromamba.exe" goto OPENCL_INSTALL_ERROR
    move /Y "%TOOLS_DIR%\Library\bin\micromamba.exe" "%MICROMAMBA_EXE%" >nul
    if errorlevel 1 goto OPENCL_INSTALL_ERROR
    del "%TOOLS_DIR%\micromamba.tar.bz2" >nul 2>nul
    rmdir /S /Q "%TOOLS_DIR%\Library" >nul 2>nul
)

if not exist "%OPENCL_ENV%\python.exe" (
    echo [2/4] Creating Python 3.14 OpenCL + Qt environment...
    "%MICROMAMBA_EXE%" create --yes --root-prefix "%MICROMAMBA_ROOT_PREFIX%" --prefix "%OPENCL_ENV%" --channel conda-forge python=3.14 pip pyopencl pyvkfft=2025.1.1 pyside6
    if errorlevel 1 goto OPENCL_INSTALL_ERROR
) else (
    echo [2/4] Repairing the existing OpenCL environment...
    echo Removing pip Qt bindings to prevent a mixed Qt DLL runtime...
    "%OPENCL_ENV%\python.exe" -m pip uninstall -y PySide6 PySide6-Essentials PySide6-Addons shiboken6
    if errorlevel 1 goto OPENCL_INSTALL_ERROR
    "%MICROMAMBA_EXE%" install --yes --force-reinstall --root-prefix "%MICROMAMBA_ROOT_PREFIX%" --prefix "%OPENCL_ENV%" --channel conda-forge pyside6
    if errorlevel 1 goto OPENCL_INSTALL_ERROR
)

echo [3/4] Installing application-only Python packages...
echo Conda-managed Qt, NumPy, PyOpenCL, and PyVkFFT will not be replaced by pip.
"%OPENCL_ENV%\python.exe" -m pip install --only-binary=av -r requirements-opencl.txt
if errorlevel 1 goto OPENCL_INSTALL_ERROR

echo [4/4] Checking Qt and OpenCL imports...
"%OPENCL_ENV%\python.exe" -c "import sys, PySide6, shiboken6, pyopencl as cl, pyvkfft; from PySide6.QtGui import QIcon; from PySide6.QtWidgets import QApplication; print('Python:', sys.version); print('PySide6:', PySide6.__version__); print('Qt GUI: ready'); print('Shiboken:', shiboken6.__version__); print('PyOpenCL:', cl.VERSION_TEXT); print('PyVkFFT: ready')"
if errorlevel 1 goto QT_OPENCL_IMPORT_ERROR

"%OPENCL_ENV%\python.exe" -c "import pyopencl as cl; platforms=cl.get_platforms(); [print('Platform:', p.name, '| Vendor:', p.vendor) for p in platforms]; [print('  GPU:', d.name, '| Vendor:', d.vendor, '| OpenCL:', d.version) for p in platforms for d in p.get_devices(device_type=cl.device_type.GPU)]"
if errorlevel 1 (
    echo.
    echo [WARNING] No usable OpenCL platform was found.
    echo Check the AMD/NVIDIA graphics driver and OpenCL ICD registration.
    echo The app can still run in CPU mode.
)

echo.
echo OpenCL environment installation completed.
echo Start this environment with run_opencl.bat.
pause
exit /b 0

:QT_OPENCL_IMPORT_ERROR
echo.
echo [ERROR] Qt/PySide6 or OpenCL imports failed after installation.
echo The environment may have an incomplete package installation.
echo Delete the .venv-opencl folder and run install_opencl.bat again.
pause
exit /b 1

:OPENCL_INSTALL_ERROR
echo.
echo [ERROR] OpenCL environment installation failed.
echo Check internet access, Windows x64, and conda-forge availability.
echo If no GPU is detected, install a compatible AMD/NVIDIA display driver with OpenCL support.
pause
exit /b 1
