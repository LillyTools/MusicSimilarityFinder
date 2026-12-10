@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] The application environment does not exist.
    echo Run install.bat first.
    echo.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,12) else 1)" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] The current .venv uses Python older than 3.12.
    pause
    exit /b 1
)

echo ============================================
echo   Music Similarity Finder - NVIDIA CUDA
echo ============================================
echo.
echo This installs the optional PyTorch 2.15.0 CUDA 13.2 backend.
echo It does not install or modify the NVIDIA display driver.
echo A compatible NVIDIA GPU and driver are required.
echo.
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto GPU_INSTALL_ERROR

".venv\Scripts\python.exe" -m pip install --upgrade "torch==2.15.0" --index-url https://download.pytorch.org/whl/cu132
if errorlevel 1 goto GPU_INSTALL_ERROR

echo.
echo Checking PyTorch CUDA access...
".venv\Scripts\python.exe" -c "import torch; print('PyTorch:', torch.__version__); print('CUDA runtime:', torch.version.cuda); print('CUDA available:', torch.cuda.is_available()); [print(f'GPU {i}: {torch.cuda.get_device_name(i)}') for i in range(torch.cuda.device_count())]"
if errorlevel 1 goto GPU_INSTALL_ERROR

echo.
echo Optional CUDA backend installation completed.
echo If CUDA available is False, check the NVIDIA GPU model and driver.
echo CPU mode remains available in the application.
pause
exit /b 0

:GPU_INSTALL_ERROR
echo.
echo [ERROR] The optional PyTorch CUDA backend could not be installed.
echo Check Python 3.12+, Windows x64, internet access, and the official PyTorch selector.
echo https://pytorch.org/get-started/locally/
pause
exit /b 1
