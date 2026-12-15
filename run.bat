@echo off
cd /d "%~dp0"

set "PY_CMD="

for /d %%D in ("%LocalAppData%\Programs\Python\Python3*" "C:\Python3*" "%ProgramFiles%\Python3*" "%UserProfile%\anaconda3" "%UserProfile%\miniconda3") do (
    if exist "%%~D\python.exe" (
        set "PY_CMD="%%~D\python.exe""
        goto :found_py
    )
)

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 -c "import sys; exit(0 if 'WindowsApps' not in sys.executable else 1)" >nul 2>&1
    if %errorlevel%==0 (
        set "PY_CMD=py -3"
        goto :found_py
    )
)

for /f "delims=" %%P in ('where python 2^>nul') do (
    echo %%P | findstr /i /v "WindowsApps" >nul
    if not errorlevel 1 (
        set "PY_CMD="%%P""
        goto :found_py
    )
)

:found_py
if not defined PY_CMD (
    echo [VoiceDeck] Real Python installation was not found (only WindowsApps alias exists).
    echo Please tell Pickle to build the standalone VoiceDeck.exe!
    pause
    exit /b 1
)

echo [VoiceDeck] Using Python: %PY_CMD%

if not exist ".venv\Scripts\python.exe" (
    echo [VoiceDeck] Creating virtual environment...
    %PY_CMD% -m venv .venv
)

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import numpy, sounddevice, tkinter" >nul 2>&1
    if errorlevel 1 (
        echo [VoiceDeck] Installing required packages...
        ".venv\Scripts\python.exe" -m pip install -r requirements.txt
        if errorlevel 1 (
            pause
            exit /b 1
        )
    )
    echo [VoiceDeck] Launching VoiceDeck...
    ".venv\Scripts\python.exe" main.py
    if errorlevel 1 pause
    exit /b 0
)

echo [VoiceDeck] Launching directly...
%PY_CMD% -c "import numpy, sounddevice, tkinter" >nul 2>&1
if errorlevel 1 (
    %PY_CMD% -m pip install --user -r requirements.txt
)
%PY_CMD% main.py
if errorlevel 1 pause
