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
    echo Python公式インストーラで「Add python.exe to PATH」にチェックを入れてインストールするか、
    echo 単体 .exe 版が必要ならお知らせください!
    pause
    exit /b 1
)

echo [VoiceDeck] 使用するPython: %PY_CMD%

if not exist ".venv\Scripts\python.exe" (
    echo [VoiceDeck] 初回セットアップ中...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [VoiceDeck] 仮想環境の作成に失敗しました。
        pause
        exit /b 1
    )
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [VoiceDeck] パッケージのインストールに失敗しました。
        pause
        exit /b 1
    )
)

start "" .venv\Scripts\pythonw.exe main.py
