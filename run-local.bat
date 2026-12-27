@echo off
setlocal enabledelayedexpansion

title FabRoom Local Backend
set "ROOT_DIR=%~dp0"
set "APP_DIR=%ROOT_DIR%fabroom"
set "ENV_FILE=%APP_DIR%\backend\.env"
set "ENV_EXAMPLE=%APP_DIR%\backend\.env.example"

echo [FabRoom] Checking Docker...
where docker >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Docker CLI not found. Please install Docker Desktop first.
    pause
    exit /b 1
)

docker info >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Docker Desktop is not running. Please start Docker Desktop and try again.
    pause
    exit /b 1
)

if not exist "%ENV_FILE%" (
    echo [FabRoom] Creating backend\.env from .env.example...
    copy /Y "%ENV_EXAMPLE%" "%ENV_FILE%" >nul

    where python >nul 2>&1
    if not errorlevel 1 (
        echo [FabRoom] Generating random local secrets in backend\.env...
        python -c "import pathlib, secrets; p = pathlib.Path(r'%ENV_FILE%'); keys = {'DB_SECRET=', 'SESSION_SECRET=', 'CSRF_SECRET=', 'JWT_SECRET=', 'SIGNED_SECRET='}; lines = p.read_text(encoding='utf-8').splitlines(); out = [f'{l}{secrets.token_hex(32)}' if l.strip() in keys else l for l in lines]; p.write_text('\n'.join(out) + '\n', encoding='utf-8')"
    ) else (
        echo [WARN] Python not found. Please fill DB_SECRET, SESSION_SECRET, JWT_SECRET, SIGNED_SECRET in fabroom\backend\.env.
    )
)

pushd "%APP_DIR%"
echo [FabRoom] Starting backend stack (PostgreSQL, Redis, FastAPI, Celery, Mailpit)...
docker compose up -d --build
if errorlevel 1 (
    echo [ERROR] Failed to start Docker Compose stack.
    popd
    pause
    exit /b 1
)

echo [FabRoom] Waiting for backend container to initialize...
timeout /t 8 /nobreak >nul

echo [FabRoom] Running database migrations (alembic upgrade head)...
docker compose exec -T backend alembic upgrade head
if errorlevel 1 (
    echo [WARN] Migration returned non-zero exit code. Check logs with: docker compose logs backend
)

popd

echo.
echo ========================================================
echo  FabRoom Backend is running locally!
echo   - API:         http://localhost:5000
echo   - OpenAPI Docs:http://localhost:5000/docs
echo   - Mailpit UI:  http://localhost:8026
echo   - Flower UI:   http://localhost:5556
echo   - PostgreSQL:  localhost:5435
echo   - Redis:       localhost:6379
echo.
echo  To stop:  cd fabroom ^&^& docker compose down
echo  To logs:  cd fabroom ^&^& docker compose logs -f backend
echo ========================================================
pause
