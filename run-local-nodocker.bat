@echo off
title FabRoom Local Backend (No Docker / SQLite)
set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%fabroom\backend"
set "VENV_PY=%BACKEND_DIR%\.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [FabRoom] Creating Python 3.12 virtualenv in fabroom\backend\.venv...
    where uv >nul 2>&1
    if not errorlevel 1 (
        pushd "%BACKEND_DIR%"
        uv venv .venv --python 3.12
        uv pip install --python .venv\Scripts\python.exe -e ".[test]"
        popd
    ) else (
        echo [ERROR] Neither fabroom\backend\.venv nor uv found. Please install uv or create the venv first.
        pause
        exit /b 1
    )
)

pushd "%BACKEND_DIR%"
echo [FabRoom] Starting FastAPI backend on http://127.0.0.1:5000 (SQLite mode, no Docker)...
"%VENV_PY%" scripts\run_local_sqlite.py
popd
pause
