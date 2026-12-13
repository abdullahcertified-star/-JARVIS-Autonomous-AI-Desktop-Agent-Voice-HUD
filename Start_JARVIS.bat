@echo off
setlocal
cd /d "%~dp0"
title J.A.R.V.I.S. Launcher

echo ============================================
echo   J.A.R.V.I.S. Autonomous Desktop Agent
echo ============================================
echo.

REM 1. Check Python & create .venv on first run
if not exist ".venv\Scripts\python.exe" (
    echo [Setup] Creating Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Python 3.10+ not found in PATH. Install Python first.
        pause
        exit /b 1
    )
    echo [Setup] Installing dependencies...
    .venv\Scripts\python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install requirements.
        pause
        exit /b 1
    )
)

REM 2. Ensure .env exists and has a real GEMINI_API_KEY
if not exist ".env" (
    if exist ".env.example" (
        copy ".env.example" ".env" >nul
        echo [Setup] Created .env from .env.example.
    )
)

.venv\Scripts\python -c "import os; from dotenv import load_dotenv; load_dotenv('.env'); k=os.getenv('GEMINI_API_KEY','').strip(); exit(0 if k and 'YOUR_GEMINI_API_KEY' not in k.upper() else 1)"
if errorlevel 1 (
    echo [ACTION REQUIRED] GEMINI_API_KEY is missing or still a placeholder in .env.
    echo Opening .env in Notepad -- paste your key, press Ctrl+S, and close Notepad to continue...
    notepad ".env"
)

REM 3. Forward DroidCam ADB USB port if phone is attached (ignore if not connected)
where adb >nul 2>nul
if %errorlevel%==0 (
    adb forward tcp:4747 tcp:4747 >nul 2>nul
)

REM 4. Launch JARVIS Voice + 3D HUD
echo [Launch] Starting J.A.R.V.I.S...
.venv\Scripts\python -m voice.main

if errorlevel 1 (
    echo.
    echo [JARVIS exited with an error.]
    pause
)
