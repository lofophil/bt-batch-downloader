@echo off
REM ============================================================
REM  BT Downloader - build as ONE SINGLE EXE
REM  Slower startup, higher antivirus false-positive rate.
REM  Use build.bat instead for the faster folder version.
REM ============================================================
cd /d "%~dp0"

reg add "HKCU\Console" /v QuickEdit /t REG_DWORD /d 0 /f >nul 2>&1

where python >nul 2>&1
if errorlevel 1 goto nopython

python "%~dp0build_exe.py" --onefile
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
