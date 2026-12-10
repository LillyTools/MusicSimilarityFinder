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
echo Creates a separate Python 3.14 environment with PyOpenCL and VkFFT.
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
    echo [2/4] Creating Python 3.14 OpenCL environment...
    "%MICROMAMBA_EXE%" create --yes --root-prefix "%MICROMAMBA_ROOT_PREFIX%" --prefix "%OPENCL_ENV%" --channel conda-forge python=3.14 pip pyopencl pyvkfft=2025.1.1
    if errorlevel 1 goto OPENCL_INSTALL_ERROR
) else (
    echo [2/4] Reusing existing OpenCL environment...
)

echo [3/4] Installing application requirements...
echo Conda-managed NumPy, PyOpenCL, and PyVkFFT will not be force-upgraded.
"%OPENCL_ENV%\python.exe" -m pip install --only-binary=av -r requirements.txt
if errorlevel 1 goto OPENCL_INSTALL_ERROR

echo [4/4] Checking the OpenCL platform list...
"%OPENCL_ENV%\python.exe" -c "import pyopencl as cl, pyvkfft; print('PyOpenCL:', cl.VERSION_TEXT); print('VkFFT:', pyvkfft.__version__ if hasattr(pyvkfft, '__version__') else 'installed'); platforms=cl.get_platforms(); [print('Platform:', p.name, '| Vendor:', p.vendor) for p in platforms]; [print('  GPU:', d.name, '| Vendor:', d.vendor, '| OpenCL:', d.version) for p in platforms for d in p.get_devices(device_type=cl.device_type.GPU)]"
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

:OPENCL_INSTALL_ERROR
echo.
echo [ERROR] OpenCL environment installation failed.
echo Check internet access, Windows x64, and conda-forge availability.
echo If no GPU is detected, install a compatible AMD/NVIDIA display driver with OpenCL support.
pause
exit /b 1
