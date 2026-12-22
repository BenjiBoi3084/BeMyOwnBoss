@echo off
cd /d "%~dp0"

echo Checking dependencies...
".venv\Scripts\python.exe" -c "import flask" >nul 2>&1
if errorlevel 1 (
    echo Installing Flask into .venv...
    ".venv\Scripts\pip.exe" install flask
)

echo Starting Be My Own Boss Dashboard...
".venv\Scripts\python.exe" src\app.py
pause
