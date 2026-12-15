@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

set "PY_CMD="

where python >nul 2>&1
if %errorlevel%==0 (
    python -c "import sys" >nul 2>&1
    if !errorlevel!==0 set "PY_CMD=python"
)

if not defined PY_CMD (
    where py >nul 2>&1
    if %errorlevel%==0 (
        py -3 -c "import sys" >nul 2>&1
        if !errorlevel!==0 set "PY_CMD=py -3"
    )
)

if not defined PY_CMD (
    for /d %%D in ("%LocalAppData%\Programs\Python\Python3*" "C:\Python3*" "%ProgramFiles%\Python3*") do (
        if exist "%%~D\python.exe" (
            set "PY_CMD="%%~D\python.exe""
            goto :found_py
        )
    )
)

:found_py
if not defined PY_CMD (
    echo [VoiceDeck] Pythonが見つかりませんでした。
    pause
    exit /b 1
)

echo [VoiceDeck] 使用するPython: %PY_CMD%

if not exist ".venv\Scripts\python.exe" (
    echo [VoiceDeck] 初回セットアップ中...
    %PY_CMD% -m venv .venv
)

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import numpy, sounddevice" >nul 2>&1
    if errorlevel 1 (
        echo [VoiceDeck] 必要なパッケージをインストール中...
        ".venv\Scripts\python.exe" -m pip install --upgrade pip
        ".venv\Scripts\python.exe" -m pip install -r requirements.txt
        if errorlevel 1 (
            echo [VoiceDeck] パッケージのインストールに失敗しました。
            pause
            exit /b 1
        )
    )
    if exist ".venv\Scripts\pythonw.exe" (
        start "" ".venv\Scripts\pythonw.exe" main.py
    ) else (
        start "" ".venv\Scripts\python.exe" main.py
    )
    exit /b 0
)

echo [VoiceDeck] 仮想環境を使わずに直接セットアップ・起動します...
%PY_CMD% -c "import numpy, sounddevice" >nul 2>&1
if errorlevel 1 (
    %PY_CMD% -m pip install --user -r requirements.txt
    if errorlevel 1 (
        echo [VoiceDeck] パッケージのインストールに失敗しました。
        pause
        exit /b 1
    )
)
start "" %PY_CMD% main.py
