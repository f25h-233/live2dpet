@echo off
REM --------------------------------------------------------
REM  Live2D Pet - Portable Python Setup (Batch Wrapper)
REM --------------------------------------------------------
REM  Double-click this or run from command line.
REM  It invokes the PowerShell script with the right policy.
REM
REM  Usage:
REM    scripts\setup_portable_python.bat                    [defaults, official sources]
REM    scripts\setup_portable_python.bat -Mirror tsinghua   [use Tsinghua mirror, faster in China]
REM    scripts\setup_portable_python.bat -ReleaseDir dist\Live2DPet-vX.X.X
REM --------------------------------------------------------

cd /d "%~dp0.."

set PS_SCRIPT=scripts\setup_portable_python.ps1

if not exist "%PS_SCRIPT%" (
    echo [ERROR] PowerShell script not found: %PS_SCRIPT%
    pause
    exit /b 1
)

echo ================================================
echo   Live2D Pet - Portable Python Setup
echo ================================================
echo.
echo This will download the embeddable Python and
echo pre-install all dependencies.
echo Internet connection required.
echo.
echo Recommended: add -Mirror tsinghua for fast downloads in China
echo   scripts\setup_portable_python -Mirror tsinghua
echo.

powershell.exe -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*

if %ERRORLEVEL% neq 0 (
    echo.
    echo [WARNING] Setup exited with code %ERRORLEVEL%.
    echo Check the messages above for details.
    pause
    exit /b %ERRORLEVEL%
)

echo.
echo Done. You can now run start_pet.bat
echo (it will automatically use the bundled Python).
echo.
pause
