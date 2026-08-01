@echo off
REM --------------------------------------------------------
REM  Live2D Pet - Install Large Optional Packages
REM --------------------------------------------------------
REM  Double-click this script after unzipping the release
REM  to install storage-heavy packages (PyTorch, etc.)
REM  into the bundled portable Python.
REM
REM  These packages are NOT pre-installed to keep the
REM  download size manageable. Run this script once.
REM --------------------------------------------------------

cd /d "%~dp0"

REM -- Use bundled portable Python --
set PYTHON=.\runtime\python.exe
if not exist "%PYTHON%" (
    echo [ERROR] Bundled Python not found at: %PYTHON%
    echo.
    echo Make sure you've unzipped the full package and
    echo run this script from the Live2DPet release directory.
    echo.
    echo If you're using your own Python instead, install manually:
    echo   pip install torch torchvision torchaudio
    echo.
    pause
    exit /b 1
)

echo ====================================================
echo   Live2D Pet - Install Extra Packages
echo ====================================================
echo.
echo This will install PyTorch (CPU version) - for future
echo AI features. Download size: ~200-300 MB.
echo.
echo Press any key to continue, or close this window to skip.
echo.
pause >nul

echo.
echo Installing PyTorch (CPU only)...
echo This may take a few minutes depending on your internet speed.
echo.

"%PYTHON%" -m pip install torch torchvision torchaudio ^
    --index-url https://download.pytorch.org/whl/cpu ^
    --progress-bar on

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [WARNING] Installation may have had issues.
    echo Check the messages above. If PyTorch is not needed for
    echo your use case, you can skip this and use the app anyway.
) else (
    echo.
    echo [OK] PyTorch and related packages installed successfully!
)

echo.
echo ====================================================
echo   Done!
echo ====================================================
echo.
echo Next steps:
echo   1. Edit config.yaml to set your LLM API key and GSV paths
echo   2. Download and start GPT-SoVITS (for voice synthesis)
echo   3. Double-click start_pet.bat to launch!
echo.
pause
