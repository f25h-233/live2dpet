@echo off
REM --------------------------------------------------------
REM  Live2D Desktop Pet - One-Click Launcher
REM --------------------------------------------------------
REM  Starts all processes in separate console
REM  windows plus a unified log monitor.
REM  Close each window to stop that process.
REM --------------------------------------------------------

cd /d "%~dp0"

REM -- Detect Python: bundled portable runtime first, then PATH --
set PYTHON=python
if exist "%~dp0runtime\python.exe" (
    set PYTHON=%~dp0runtime\python.exe
    echo [OK] Using bundled Python: runtime\python.exe
) else (
    where python >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Python not found.
        echo   - Portable version bundled with this package: make sure
        echo     runtime\python.exe exists ^(run setup_portable_python.ps1^)
        echo   - System Python: install Python 3.11+ and add to PATH
        echo Download: https://www.python.org/downloads/
        pause
        exit /b 1
    )
    echo [OK] Using system Python: python
)

echo.
echo ============================================
echo   Live2D Desktop Pet
echo   Project: %cd%
echo ============================================
echo.

REM Create logs directory if missing
if not exist "logs" mkdir logs

REM Tell frontend NOT to spawn backends (we launch them here)
set LIVE2DPET_EXTERNAL_BACKENDS=1

echo [1/5] Starting Log Monitor...
start "Log Monitor" cmd /k "cd /d %cd% && "%PYTHON%" scripts\log_monitor.py --log-dir logs"

echo [2/5] Starting Monitor Backend...
start "Monitor Backend" cmd /k "cd /d %cd% && "%PYTHON%" -m monitor_backend.main"

echo [3/5] Starting GSV Backend...
start "GSV Backend" cmd /k "cd /d %cd% && "%PYTHON%" -m gsv_backend.main"

echo [4/5] Starting LLM Backend...
start "LLM Backend" cmd /k "cd /d %cd% && "%PYTHON%" -m llm_backend.main"

echo [5/5] Starting Frontend (waiting for backends)...
start "Frontend UI" cmd /k "cd /d %cd% && timeout /t 2 /nobreak >nul && "%PYTHON%" -m frontend.main"

echo.
echo ============================================
echo   All processes launched!
echo.
echo   Windows (6 total):
echo     - Log Monitor       (unified backend logs)
echo     - Monitor Backend
echo     - GSV Backend
echo     - LLM Backend
echo     - Frontend UI       (the pet)
echo.
echo   Press any key to close this launcher...
echo ============================================
pause >nul
