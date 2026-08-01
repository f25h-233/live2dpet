@echo off
REM --------------------------------------------------------
REM  Live2D Desktop Pet - Launch All Processes
REM --------------------------------------------------------
REM  Starts all 4 processes in separate console
REM  windows. Close each window to stop that
REM  process, or press Ctrl+C in each.
REM --------------------------------------------------------

echo ============================================
echo   Live2D Desktop Pet - Starting All Processes
echo ============================================
echo.

set PROJECT_DIR=%~dp0..

REM -- Detect Python: bundled portable runtime first, then PATH --
set PYTHON=python
if exist "%PROJECT_DIR%\runtime\python.exe" (
    set PYTHON="%PROJECT_DIR%\runtime\python.exe"
)

echo [1/4] Starting Monitor Backend...
start "Monitor Backend" cmd /k "cd /d %PROJECT_DIR% && %PYTHON% -m monitor_backend.main"

echo [2/4] Starting GSV Backend...
start "GSV Backend" cmd /k "cd /d %PROJECT_DIR% && %PYTHON% -m gsv_backend.main"

echo [3/4] Starting LLM Backend...
start "LLM Backend" cmd /k "cd /d %PROJECT_DIR% && %PYTHON% -m llm_backend.main"

echo [4/4] Starting Frontend (waiting for backends)...
start "Frontend UI" cmd /k "cd /d %PROJECT_DIR% && timeout /t 2 /nobreak >nul && %PYTHON% -m frontend.main"

echo.
echo All processes launched! Check the 4 console windows.
echo Press any key to exit this launcher...
pause >nul
