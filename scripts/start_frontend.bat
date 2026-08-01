@echo off
REM --------------------------------------------------------
REM  Live2D Desktop Pet - Frontend Only
REM --------------------------------------------------------
REM  Launches only the frontend UI (it auto-spawns backends).
REM --------------------------------------------------------

set PROJECT_DIR=%~dp0..
cd /d "%PROJECT_DIR%"

REM -- Detect Python: bundled portable runtime first, then PATH --
set PYTHON=python
if exist "%PROJECT_DIR%\runtime\python.exe" (
    set PYTHON="%PROJECT_DIR%\runtime\python.exe"
)

echo ============================================
echo   Live2D Desktop Pet - Frontend
echo ============================================
echo.

%PYTHON% -m frontend.main

if errorlevel 1 (
    echo.
    echo Frontend exited with error code %errorlevel%
    pause
)
