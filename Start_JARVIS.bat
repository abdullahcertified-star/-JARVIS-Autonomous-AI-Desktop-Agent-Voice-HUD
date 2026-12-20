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
    if exist "requirements-voice.txt" (
        echo [Setup] Installing voice and 3D HUD dependencies...
        .venv\Scripts\python -m pip install -r requirements-voice.txt
        if errorlevel 1 (
            echo [ERROR] Failed to install voice dependencies.
            pause
            exit /b 1
        )
    )
)

REM 1b. Build 3D Voice HUD static export on first run if voice\web\out is missing
if not exist "voice\web\out\index.html" (
    where npm >nul 2>nul
    if %errorlevel%==0 (
        echo [Setup] Building 3D Voice HUD ^(first run only^)...
        pushd voice\web
        call npm install --no-audit --no-fund
        call npm run build
        popd
    ) else (
        echo [WARN] voice\web\out missing and Node.js/npm not found. Install Node.js 20+ and run: cd voice\web ^&^& npm install ^&^& npm run build
    )
)

REM 2. Ensure .env exists and has a real GEMINI_API_KEY (always creates & opens if missing/placeholder)
if not exist ".env" (
    if exist ".env.example" (
        copy ".env.example" ".env" >nul
        echo [Setup] Created .env from .env.example.
    ) else (
        echo GEMINI_API_KEY=YOUR_GEMINI_API_KEY_HERE>".env"
        echo [Setup] Created blank .env file.
    )
)

.venv\Scripts\python -c "import os; from dotenv import load_dotenv; load_dotenv('.env'); k=os.getenv('GEMINI_API_KEY','').strip(); exit(0 if k and 'YOUR_GEMINI_API_KEY' not in k.upper() else 1)"
if errorlevel 1 (
    echo [ACTION REQUIRED] GEMINI_API_KEY is missing or still a placeholder in .env.
    echo Opening .env in Notepad -- paste your key, press Ctrl+S, and close Notepad to continue...
    start /wait notepad ".env"
)

REM 3. Run quick system app & drive scan before launch
echo [Scan] Scanning installed applications and drives...
.venv\Scripts\python -c "from search.app_search import refresh_index; from actions.sys_admin import sys_admin_action; n=refresh_index(); d=sys_admin_action({'operation':'drive_overview'}); print(f'  [scan] {n} apps indexed | {d.get(\"message\",\"\")}')"

REM 4. Forward DroidCam ADB USB port if phone is attached (ignore if not connected)
where adb >nul 2>nul
if %errorlevel%==0 (
    adb forward tcp:4747 tcp:4747 >nul 2>nul
)

REM 5. Build 3D HUD web app if not built yet
if not exist "voice\web\out\index.html" (
    where npm >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Node.js / npm not found in PATH. Install Node.js to build voice\web.
        pause
        exit /b 1
    )
    echo [Setup] Building J.A.R.V.I.S. 3D HUD ^(first run^)...
    pushd "voice\web"
    call npm install
    if errorlevel 1 (
        popd
        echo [ERROR] npm install failed in voice\web.
        pause
        exit /b 1
    )
    call npm run build
    if errorlevel 1 (
        popd
        echo [ERROR] npm run build failed in voice\web.
        pause
        exit /b 1
    )
    popd
)

REM 6. Launch JARVIS Voice + 3D HUD
echo [Launch] Starting J.A.R.V.I.S...
.venv\Scripts\python -m voice.main

if errorlevel 1 (
    echo.
    echo [JARVIS exited with an error.]
    pause
)
