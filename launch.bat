@echo off
setlocal
set "APP_DIR=%~dp0"
if "%~1"=="" (
    start "" "%APP_DIR%.venv\Scripts\pythonw.exe" "%APP_DIR%main.py"
) else (
    start "" "%APP_DIR%.venv\Scripts\pythonw.exe" "%APP_DIR%main.py" "%~1"
)
