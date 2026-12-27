"""Local dev launcher without Docker (SQLite + no Redis required)."""

import datetime
import json
import os
import secrets
from pathlib import Path

import uvicorn

BACKEND_DIR = Path(__file__).resolve().parent.parent
LOCAL_DB = BACKEND_DIR / 'fabroom_local.db'
SECRETS_FILE = BACKEND_DIR / '.env.local-sqlite.json'

os.environ.setdefault('APP_ENV', 'dev')
os.environ.setdefault('APP_NAME', 'FabRoom')
os.environ.setdefault('LOG_LEVEL', 'INFO')
os.environ.setdefault('LOG_USE_STREAM', '1')
os.environ.setdefault('AUTH_SCHEME', 'password')
os.environ.setdefault('APP_ALLOW_FIRST_TIME_REGISTER', 'True')
os.environ.setdefault('APP_ADMIN_ALLOW_LIST', 'admin@fabroom.vn')
os.environ.setdefault('DEFAULT_DISPLAY_TIMEZONE', 'Asia/Ho_Chi_Minh')
os.environ.setdefault(
    'ALLOWED_ORIGINS',
    'http://localhost:3000,http://localhost:5173,http://localhost:8080,http://127.0.0.1:8080',
)
os.environ.setdefault('FRONTEND_URL', 'http://localhost:8080')
os.environ.setdefault('BACKEND_URL', 'http://localhost:5000')
os.environ.setdefault('GOOGLE_INVITE_ENABLED', 'True')
os.environ.setdefault('GOOGLE_MEET_ENABLED', 'False')
os.environ.setdefault('FABROOM_HOLD_PENDING_SLOTS', 'true')
os.environ.setdefault('DATABASE_ENGINE', 'local_sqlite')
os.environ.setdefault('DATABASE_URL', f'sqlite:///{LOCAL_DB.as_posix()}')
os.environ.setdefault('JWT_ALGO', 'HS256')
os.environ.setdefault('JWT_EXPIRE_IN_MINS', '10080')
os.environ.setdefault('SERVICE_EMAIL', 'no-reply@fabroom.vn')

# Persist local-only secrets so restarting does not break existing SQLite rows
if SECRETS_FILE.exists():
    saved_secrets = json.loads(SECRETS_FILE.read_text(encoding='utf-8'))
else:
    saved_secrets = {
        key: secrets.token_hex(32)
        for key in ('DB_SECRET', 'SESSION_SECRET', 'CSRF_SECRET', 'JWT_SECRET', 'SIGNED_SECRET')
    }
    SECRETS_FILE.write_text(json.dumps(saved_secrets, indent=2), encoding='utf-8')

for key, val in saved_secrets.items():
    os.environ.setdefault(key, val)

# Explicitly ensure Redis is disabled for zero-dependency local testing
os.environ.pop('REDIS_URL', None)

from appointment.database import fabroom_models, models  # noqa: E402, F401
from appointment.dependencies.database import get_engine_and_session  # noqa: E402
from appointment.main import server  # noqa: E402


def seed_mock_google_and_rooms(db) -> None:
    """For local UI preview only: mark existing subscriber as setup with mock Google calendars and sample rooms."""
    subscribers = db.query(models.Subscriber).all()
    for subscriber in subscribers:
        changed = False
        if (subscriber.ftue_level or 0) < 100:
            subscriber.ftue_level = 100
            changed = True
        if not subscriber.timezone:
            subscriber.timezone = 'Asia/Ho_Chi_Minh'
            changed = True
        if changed:
            db.add(subscriber)
            db.flush()

        google_conn = (
            db.query(models.ExternalConnections)
            .filter(
                models.ExternalConnections.owner_id == subscriber.id,
                models.ExternalConnections.type == models.ExternalConnectionType.google,
            )
            .first()
        )
        if not google_conn:
            google_conn = models.ExternalConnections(
                owner_id=subscriber.id,
                name=subscriber.email,
                type=models.ExternalConnectionType.google,
                type_id=f'local-mock-google-{subscriber.id}',
                token=json.dumps({'token': 'local-mock-token', 'scopes': []}),
                status=models.ExternalConnectionStatus.ok,
            )
            db.add(google_conn)
            db.flush()

        cal_specs = [
            ('FabLab Alpha Calendar', 'fablab-alpha@local.fabroom.vn', '#1373d9', 'FabLab Alpha', 'FL-A1', 12, False),
            (
                'Pitching Room 01 Calendar',
                'pitching-01@local.fabroom.vn',
                '#0f766e',
                'Pitching Room 01',
                'PR-01',
                30,
                True,
            ),
        ]
        for title, cal_url, color, room_name, room_code, capacity, req_approval in cal_specs:
            cal = (
                db.query(models.Calendar)
                .filter(
                    models.Calendar.owner_id == subscriber.id,
                    models.Calendar.provider == models.CalendarProvider.google,
                    models.Calendar.title == title,
                )
                .first()
            )
            if not cal:
                cal = models.Calendar(
                    owner_id=subscriber.id,
                    external_connection_id=google_conn.id,
                    provider=models.CalendarProvider.google,
                    title=title,
                    color=color,
                    url=cal_url,
                    user=cal_url,
                    password='',
                    connected=True,
                )
                db.add(cal)
                db.flush()

            room_exists = (
                db.query(fabroom_models.RoomProfile)
                .filter(fabroom_models.RoomProfile.code == room_code)
                .first()
            )
            if not room_exists:
                schedule = (
                    db.query(models.Schedule)
                    .filter(models.Schedule.calendar_id == cal.id)
                    .first()
                )
                if not schedule:
                    schedule = models.Schedule(
                        calendar_id=cal.id,
                        owner_id=subscriber.id,
                        active=True,
                        name=f'{room_name} Schedule',
                        slug=room_code.lower(),
                        location_type=models.LocationType.inperson,
                        start_date=datetime.date.today(),
                        end_date=datetime.date.today() + datetime.timedelta(days=365),
                        start_time=datetime.time(1, 0),
                        end_time=datetime.time(11, 0),
                        weekdays=[1, 2, 3, 4, 5],
                        slot_duration=30,
                        booking_confirmation=req_approval,
                        timezone='Asia/Ho_Chi_Minh',
                    )
                    db.add(schedule)
                    db.flush()

                db.add(
                    fabroom_models.RoomProfile(
                        calendar_id=cal.id,
                        schedule_id=schedule.id,
                        name=room_name,
                        code=room_code,
                        floor_or_zone='Floor 2 - Innovation Hub',
                        capacity=capacity,
                        amenities=['projector', 'tv', 'whiteboard', 'mic'],
                        status=fabroom_models.RoomStatus.active,
                        description=f'{room_name} (local preview room)',
                        requires_approval=req_approval,
                    )
                )
    db.commit()


def main():
    engine, session_local = get_engine_and_session()
    models.Base.metadata.create_all(bind=engine)
    db = session_local()
    try:
        seed_mock_google_and_rooms(db)
    except Exception as exc:
        print(f'[WARN] Could not seed mock Google/room data (try deleting fabroom_local.db if secrets changed): {exc}')
        db.rollback()
    finally:
        db.close()

    app = server()
    print('FabRoom Local (No-Docker / SQLite) starting at http://127.0.0.1:5000')
    print('OpenAPI Docs: http://127.0.0.1:5000/docs')
    print(f'Database file: {LOCAL_DB}')
    print('Note: Mock Google Calendar & sample rooms are auto-seeded for any registered local user.')
    uvicorn.run(app, host='127.0.0.1', port=5000)


if __name__ == '__main__':
    main()
