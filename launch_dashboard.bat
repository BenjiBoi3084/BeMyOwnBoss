@echo off
setlocal
cd /d "%~dp0"

if "%PORT%"=="" set "PORT=5050"

if not exist ".venv\Scripts\python.exe" (
    echo First-time setup: creating Python virtual environment...
    where py >nul 2>&1
    if not errorlevel 1 (
        py -3 -m venv .venv
    ) else (
        where python >nul 2>&1
        if errorlevel 1 (
            echo.
            echo Python was not found on this computer.
            echo Please install Python from https://www.python.org/downloads/
            echo IMPORTANT: Check the box "Add python.exe to PATH" during installation, then run this file again.
            echo.
            pause
            exit /b 1
        )
        python -m venv .venv
    )
)

echo Checking required packages...
".venv\Scripts\python.exe" -c "import flask, pandas, openpyxl, plotly, PIL, pillow_heif, pypdf, rapidocr_onnxruntime, google.genai" >nul 2>&1
if errorlevel 1 (
    echo Installing required packages ^(this only happens once and may take a minute^)...
    ".venv\Scripts\pip.exe" install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo Could not install required packages. Please make sure you are connected to the internet and try again.
        echo.
        pause
        exit /b 1
    )
)

echo.
echo Starting Be My Own Boss Dashboard at http://127.0.0.1:%PORT%
echo Keep this window open while using the dashboard. Close it when you are done.
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:%PORT%"
".venv\Scripts\python.exe" src\app.py
pause
