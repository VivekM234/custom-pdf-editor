@echo off
setlocal
set "APP_DIR=%~dp0"

if not exist "%APP_DIR%.venv\Scripts\pythonw.exe" (
    echo Setting up Python virtual environment for Custom PDF Editor...
    python -m venv "%APP_DIR%.venv"
    if errorlevel 1 (
        echo Failed to create virtual environment. Ensure Python 3.10+ is installed and on PATH.
        pause
        exit /b 1
    )
    "%APP_DIR%.venv\Scripts\python.exe" -m pip install --upgrade pip
    "%APP_DIR%.venv\Scripts\pip.exe" install -r "%APP_DIR%requirements.txt"
)

if "%~1"=="" (
    start "" "%APP_DIR%.venv\Scripts\pythonw.exe" "%APP_DIR%main.py"
) else (
    start "" "%APP_DIR%.venv\Scripts\pythonw.exe" "%APP_DIR%main.py" "%~1"
)
