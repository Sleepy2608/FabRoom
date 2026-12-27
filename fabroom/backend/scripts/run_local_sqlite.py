"""Local dev launcher without Docker (SQLite + no Redis required)."""

import os
import secrets
from pathlib import Path

import uvicorn

BACKEND_DIR = Path(__file__).resolve().parent.parent
LOCAL_DB = BACKEND_DIR / 'fabroom_local.db'

os.environ.setdefault('APP_ENV', 'dev')
os.environ.setdefault('APP_NAME', 'FabRoom')
os.environ.setdefault('LOG_LEVEL', 'INFO')
os.environ.setdefault('LOG_USE_STREAM', '1')
os.environ.setdefault('AUTH_SCHEME', 'password')
os.environ.setdefault('APP_ALLOW_FIRST_TIME_REGISTER', 'True')
os.environ.setdefault('APP_ADMIN_ALLOW_LIST', 'admin@fabroom.local')
os.environ.setdefault('DEFAULT_DISPLAY_TIMEZONE', 'Asia/Ho_Chi_Minh')
os.environ.setdefault('ALLOWED_ORIGINS', 'http://localhost:3000,http://localhost:5173,http://localhost:8080,http://127.0.0.1:8080')
os.environ.setdefault('FRONTEND_URL', 'http://localhost:3000')
os.environ.setdefault('BACKEND_URL', 'http://localhost:5000')
os.environ.setdefault('GOOGLE_INVITE_ENABLED', 'True')
os.environ.setdefault('GOOGLE_MEET_ENABLED', 'False')
os.environ.setdefault('FABROOM_HOLD_PENDING_SLOTS', 'true')
os.environ.setdefault('DATABASE_ENGINE', 'local_sqlite')
os.environ.setdefault('DATABASE_URL', f'sqlite:///{LOCAL_DB.as_posix()}')
os.environ.setdefault('JWT_ALGO', 'HS256')
os.environ.setdefault('JWT_EXPIRE_IN_MINS', '10080')
os.environ.setdefault('SERVICE_EMAIL', 'no-reply@fabroom.local')

# Generate ephemeral secrets if not supplied via environment for local-only testing
for key in ('DB_SECRET', 'SESSION_SECRET', 'CSRF_SECRET', 'JWT_SECRET', 'SIGNED_SECRET'):
    if not os.environ.get(key):
        os.environ[key] = secrets.token_hex(32)

# Explicitly ensure Redis is disabled for zero-dependency local testing
os.environ.pop('REDIS_URL', None)

from appointment.database import fabroom_models, models  # noqa: E402, F401
from appointment.dependencies.database import get_engine_and_session  # noqa: E402
from appointment.main import server  # noqa: E402


def main():
    engine, _ = get_engine_and_session()
    models.Base.metadata.create_all(bind=engine)
    app = server()
    print('FabRoom Local (No-Docker / SQLite) starting at http://127.0.0.1:5000')
    print('OpenAPI Docs: http://127.0.0.1:5000/docs')
    print(f'Database file: {LOCAL_DB}')
    print('Note: Redis, Celery, Mailpit, and PostgreSQL are disabled in this mode.')
    uvicorn.run(app, host='127.0.0.1', port=5000)


if __name__ == '__main__':
    main()
