@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "OPENCL_PYTHON=%CD%\.venv-opencl\python.exe"
if not exist "%OPENCL_PYTHON%" (
    echo [ERROR] The OpenCL Python environment does not exist.
    echo Run install_opencl.bat first.
    pause
    exit /b 1
)

echo ============================================
echo   Music Similarity Finder - OpenCL Diagnostic
echo ============================================
echo.
echo This diagnostic deliberately uses .venv-opencl.
echo The ordinary run.bat environment does not include PyOpenCL.
echo.

"%OPENCL_PYTHON%" -c "import sys; print('Python executable:', sys.executable); print('Python version:', sys.version)"
if errorlevel 1 goto DIAGNOSTIC_ERROR

"%OPENCL_PYTHON%" -c "import PySide6, shiboken6; from PySide6.QtGui import QIcon; from PySide6.QtWidgets import QApplication; print('PySide6:', PySide6.__version__); print('Qt GUI: ready'); print('Shiboken:', shiboken6.__version__)"
if errorlevel 1 goto QT_IMPORT_ERROR

"%OPENCL_PYTHON%" -c "import pyopencl as cl, pyvkfft; print('PyOpenCL:', cl.VERSION_TEXT); print('PyVkFFT:', getattr(pyvkfft, '__version__', 'installed')); print(''); platforms=cl.get_platforms(); print('OpenCL platform count:', len(platforms)); [(print('PLATFORM', i, '|', p.name, '| vendor:', p.vendor, '| version:', p.version), [(print('  GPU', j, '|', d.name, '| vendor:', d.vendor, '| version:', d.version, '| driver:', d.driver_version, '| memory MiB:', d.global_mem_size//(1024*1024), '| compute units:', d.max_compute_units, '| available:', d.available, '| compiler:', d.compiler_available)) for j,d in enumerate(p.get_devices(device_type=cl.device_type.GPU))]) for i,p in enumerate(platforms)]; print(''); raise SystemExit(0 if any(p.get_devices(device_type=cl.device_type.GPU) for p in platforms) else 2)"
if errorlevel 2 goto NO_OPENCL_GPU
if errorlevel 1 goto DIAGNOSTIC_ERROR

echo.
echo [OK] OpenCL platform and GPU devices were detected.
echo Use run_opencl.bat to start the app in this same environment.
pause
exit /b 0

:NO_OPENCL_GPU
echo.
echo [WARNING] PyOpenCL is installed, but no OpenCL GPU device was returned.
echo Check AMD Adrenalin driver installation and OpenCL ICD registration.
echo Also check whether the integrated GPU is enabled in BIOS and Device Manager.
pause
exit /b 2

:QT_IMPORT_ERROR
echo.
echo [ERROR] PySide6 Qt GUI DLL import failed.
echo Run install_opencl.bat to repair the Conda-managed Qt runtime.
pause
exit /b 1

:DIAGNOSTIC_ERROR
echo.
echo [ERROR] OpenCL diagnostic failed.
echo Run install_opencl.bat again and inspect the error above.
pause
exit /b 1
