@echo off
REM --------------------------------------------------------
REM  Live2D Desktop Pet - Debug Mode
REM --------------------------------------------------------
REM  Enables parts diagnostic logging.
REM  Pure Python v2 renderer is the DEFAULT now.
REM
REM  To test the C++ renderer instead:
REM    set LIVE2DPET_FORCE_RENDERER=v2cpp
REM --------------------------------------------------------

set PROJECT_DIR=%~dp0..
cd /d "%PROJECT_DIR%"

REM -- Detect Python: bundled portable runtime first, then PATH --
set PYTHON=python
if exist "%PROJECT_DIR%\runtime\python.exe" (
    set PYTHON="%PROJECT_DIR%\runtime\python.exe"
)

REM Print all model parts after loading
set LIVE2DPET_DEBUG_PARTS=1

echo ============================================
echo   Live2D Desktop Pet - DEBUG MODE
echo ============================================
echo   Parts diagnostic: ON
echo   Project: %PROJECT_DIR%
echo.

%PYTHON% -m frontend.main

pause
