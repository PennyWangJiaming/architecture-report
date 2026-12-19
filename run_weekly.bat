@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found: .venv\Scripts\python.exe
    echo Please follow README.md to create .venv and install requirements.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" weekly.py %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo weekly.py exited with code %RC%. See data\weekly.log for details.
    pause
) else if "%~1"=="" (
    pause
)

exit /b %RC%
