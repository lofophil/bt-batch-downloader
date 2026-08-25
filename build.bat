@echo off
REM ============================================================
REM  BT Downloader - build launcher (pure ASCII, no encoding issue)
REM  All Chinese messages are printed by Python, not by this file.
REM ============================================================
cd /d "%~dp0"

REM Disable QuickEdit so a stray mouse click cannot freeze the build
reg add "HKCU\Console" /v QuickEdit /t REG_DWORD /d 0 /f >nul 2>&1

where python >nul 2>&1
if errorlevel 1 goto nopython

python "%~dp0build_exe.py"
goto end

:nopython
echo.
echo [ERROR] Python not found in PATH.
echo.
echo   Please install 64-bit Python from https://www.python.org/downloads/
echo   IMPORTANT: tick "Add python.exe to PATH" on the first install screen.
echo.

:end
echo.
pause
