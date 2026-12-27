"""Integration tests for FabRoom backend endpoints and booking rules."""

import datetime
import json

import pytest
from fastapi.testclient import TestClient

from appointment.database import models, repo
from appointment.database.fabroom_models import RoomBookingApprovalStatus, RoomProfile, RoomStatus
from appointment.dependencies import auth, database, google
from appointment.exceptions.validation import InvalidTokenException
from appointment.main import server
from defines import TEST_USER_ID


class FakeGoogleClient:
    def __init__(self, busy=None, insert_response=None, fail_meet_once=False):
        self.busy = busy or []
        self.insert_response = insert_response or {
            'id': 'g_evt_001',
            'hangoutLink': 'https://meet.google.com/fab-room-test',
        }
        self.fail_meet_once = fail_meet_once
        self.insert_calls = []
        self.delete_calls = []
        self.free_busy_calls = []

    def get_free_busy(self, calendar_ids, time_min, time_max, token):
        self.free_busy_calls.append(
            {'calendar_ids': calendar_ids, 'time_min': time_min, 'time_max': time_max}
        )
        return list(self.busy)

    def insert_event(self, calendar_id, body, token, send_updates='all', conference_data_version=None):
        self.insert_calls.append(
            {
                'calendar_id': calendar_id,
                'body': body,
                'send_updates': send_updates,
                'conference_data_version': conference_data_version,
            }
        )
        if self.fail_meet_once and conference_data_version == 1:
            self.fail_meet_once = False
            raise RuntimeError('Conference type not supported')
        return dict(self.insert_response)

    def delete_event(self, calendar_id, event_id, token, send_updates='none'):
        self.delete_calls.append({'calendar_id': calendar_id, 'event_id': event_id})
        return True


def _seed_google_calendar(db, subscriber_id: int, calendar_url: str = 'room-alpha@group.calendar.google.com'):
    token_payload = {
        'token': 'fake-access-token',
        'refresh_token': 'fake-refresh-token',
        'token_uri': 'https://oauth2.googleapis.com/token',
        'client_id': 'fake-client-id',
        'client_secret': 'fake-client-secret',
        'scopes': ['https://www.googleapis.com/auth/calendar.events'],
    }
    ec = models.ExternalConnections(
        owner_id=subscriber_id,
        name='ops@fabroom.vn',
        type=models.ExternalConnectionType.google,
        type_id='google-ops-1',
        token=json.dumps(token_payload),
        status=models.ExternalConnectionStatus.ok,
    )
    db.add(ec)
    db.flush()

    cal = models.Calendar(
        owner_id=subscriber_id,
        external_connection_id=ec.id,
        provider=models.CalendarProvider.google,
        title='FabLab Alpha Calendar',
        color='#0088cc',
        url=calendar_url,
        user=calendar_url,
        password='',
        connected=True,
    )
    db.add(cal)
    db.commit()
    db.refresh(cal)
    return cal


def _create_room(db, calendar_id: int, **overrides) -> RoomProfile:
    defaults = {
        'calendar_id': calendar_id,
        'name': 'FabLab Alpha',
        'code': 'FL-A1',
        'floor_or_zone': 'Floor 2 - Zone A',
        'capacity': 10,
        'amenities': ['projector', 'whiteboard'],
        'status': RoomStatus.active,
        'requires_approval': False,
        'min_duration_minutes': 30,
        'max_duration_minutes': 240,
        'buffer_minutes': 10,
        'max_advance_days': 30,
    }
    defaults.update(overrides)
    room = RoomProfile(**defaults)
    db.add(room)
    db.commit()
    db.refresh(room)
    return room


@pytest.fixture()
def fabroom_env(with_db, monkeypatch):
    monkeypatch.setenv('APP_ADMIN_ALLOW_LIST', 'test@example.com')
    monkeypatch.setenv('GOOGLE_MEET_ENABLED', 'True')
    monkeypatch.setenv('FABROOM_HOLD_PENDING_SLOTS', 'true')
    monkeypatch.setenv('ALLOWED_ORIGINS', 'http://localhost:3000,http://localhost:5173,*')

    fake_google = FakeGoogleClient()
    sent_emails = []

    def fake_send_mail(event, booking, room, *, cancel_token=None, reason=None):
        sent_emails.append({'event': event, 'booking_id': booking.id, 'cancel_token': cancel_token, 'reason': reason})

    monkeypatch.setattr('appointment.controller.fabroom_service.send_booking_email', fake_send_mail)

    def override_get_db():
        db = with_db()
        try:
            yield db
        finally:
            db.close()

    def override_get_admin_subscriber(authorization: str | None = None):
        # We rely on header check via dependency wrapper below
        pass

    app = server()

    def _override_get_subscriber(request=None):
        return repo.subscriber.get(with_db(), TEST_USER_ID)

    app.dependency_overrides[database.get_db] = override_get_db
    app.dependency_overrides[google.get_google_client] = lambda: fake_google
    app.dependency_overrides[database.get_redis] = lambda: None

    # Use header-based admin override while still rejecting missing Authorization
    from fastapi import Request

    def strict_admin(request: Request):
        auth_header = request.headers.get('Authorization', '')
        if auth_header != 'Bearer valid-admin-token':
            raise InvalidTokenException()
        with with_db() as db:
            return repo.subscriber.get(db, TEST_USER_ID)

    app.dependency_overrides[auth.get_admin_subscriber] = strict_admin

    client = TestClient(app)
    admin_headers = {'Authorization': 'Bearer valid-admin-token'}

    with with_db() as db:
        cal = _seed_google_calendar(db, TEST_USER_ID)
        cal_id = cal.id

    yield {
        'client': client,
        'db_factory': with_db,
        'google': fake_google,
        'emails': sent_emails,
        'admin_headers': admin_headers,
        'calendar_id': cal_id,
    }


def _future_slot(hours_from_now: int = 24, duration_minutes: int = 60):
    start = datetime.datetime.now(datetime.UTC).replace(minute=0, second=0, microsecond=0) + datetime.timedelta(
        hours=hours_from_now
    )
    end = start + datetime.timedelta(minutes=duration_minutes)
    return start, end


def test_booking_validation_rules(fabroom_env):
    client = fabroom_env['client']
    with fabroom_env['db_factory']() as db:
        room = _create_room(
            db,
            fabroom_env['calendar_id'],
            capacity=5,
            min_duration_minutes=30,
            max_duration_minutes=120,
            max_advance_days=7,
        )
        room_id = room.id

    start, end = _future_slot(24, 60)

    # Exceeds capacity
    resp = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Alice',
            'requester_email': 'alice@startup.vn',
            'organization_name': 'Startup A',
            'purpose': 'Sync',
            'attendee_count': 6,
            'start_time': start.isoformat(),
            'end_time': end.isoformat(),
        },
    )
    assert resp.status_code == 422

    # Too short
    resp = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Alice',
            'requester_email': 'alice@startup.vn',
            'organization_name': 'Startup A',
            'purpose': 'Quick Sync',
            'attendee_count': 2,
            'start_time': start.isoformat(),
            'end_time': (start + datetime.timedelta(minutes=15)).isoformat(),
        },
    )
    assert resp.status_code == 422

    # Too long
    resp = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Alice',
            'requester_email': 'alice@startup.vn',
            'organization_name': 'Startup A',
            'purpose': 'Workshop',
            'attendee_count': 2,
            'start_time': start.isoformat(),
            'end_time': (start + datetime.timedelta(minutes=180)).isoformat(),
        },
    )
    assert resp.status_code == 422

    # Beyond max_advance_days
    far_start, far_end = _future_slot(24 * 10, 60)
    resp = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Alice',
            'requester_email': 'alice@startup.vn',
            'organization_name': 'Startup A',
            'purpose': 'Far Future',
            'attendee_count': 2,
            'start_time': far_start.isoformat(),
            'end_time': far_end.isoformat(),
        },
    )
    assert resp.status_code == 422


def test_maintenance_room_blocks_booking(fabroom_env):
    client = fabroom_env['client']
    with fabroom_env['db_factory']() as db:
        room = _create_room(db, fabroom_env['calendar_id'], status=RoomStatus.maintenance)
        room_id = room.id

    start, end = _future_slot(24, 60)
    resp = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Bob',
            'requester_email': 'bob@startup.vn',
            'organization_name': 'Startup B',
            'purpose': 'Demo',
            'attendee_count': 2,
            'start_time': start.isoformat(),
            'end_time': end.isoformat(),
        },
    )
    assert resp.status_code == 409


def test_double_booking_buffer_and_google_conflict(fabroom_env):
    client = fabroom_env['client']
    fake_google = fabroom_env['google']
    with fabroom_env['db_factory']() as db:
        room = _create_room(db, fabroom_env['calendar_id'], buffer_minutes=15)
        room_id = room.id

    s1, e1 = _future_slot(24, 60)
    r1 = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'First',
            'requester_email': 'first@startup.vn',
            'organization_name': 'Org 1',
            'purpose': 'Meeting 1',
            'attendee_count': 3,
            'start_time': s1.isoformat(),
            'end_time': e1.isoformat(),
        },
    )
    assert r1.status_code == 201

    # Violates 15-minute buffer
    s2 = e1 + datetime.timedelta(minutes=5)
    e2 = s2 + datetime.timedelta(minutes=60)
    r2 = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Second',
            'requester_email': 'second@startup.vn',
            'organization_name': 'Org 2',
            'purpose': 'Meeting 2',
            'attendee_count': 3,
            'start_time': s2.isoformat(),
            'end_time': e2.isoformat(),
        },
    )
    assert r2.status_code == 409

    # Conflict from Google Calendar FreeBusy
    g_start, g_end = _future_slot(48, 60)
    fake_google.busy = [{'start': g_start, 'end': g_end}]
    r3 = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Third',
            'requester_email': 'third@startup.vn',
            'organization_name': 'Org 3',
            'purpose': 'Meeting 3',
            'attendee_count': 2,
            'start_time': g_start.isoformat(),
            'end_time': g_end.isoformat(),
        },
    )
    assert r3.status_code == 409


def test_auto_approved_booking_and_meet_link(fabroom_env):
    client = fabroom_env['client']
    fake_google = fabroom_env['google']
    with fabroom_env['db_factory']() as db:
        room = _create_room(db, fabroom_env['calendar_id'], requires_approval=False)
        room_id = room.id

    start, end = _future_slot(24, 60)
    resp = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Minh',
            'requester_email': 'MINH@Startup.VN',
            'organization_name': 'MeetCorp',
            'purpose': 'Hybrid pitch',
            'attendee_count': 4,
            'start_time': start.isoformat(),
            'end_time': end.isoformat(),
            'create_meet_link': True,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data['approval_status'] == RoomBookingApprovalStatus.auto_approved.value
    assert data['google_event_id'] == 'g_evt_001'
    assert data['meet_link'] == 'https://meet.google.com/fab-room-test'
    assert data['cancel_token']

    assert len(fake_google.insert_calls) == 1
    call = fake_google.insert_calls[0]
    assert call['conference_data_version'] == 1
    assert 'conferenceData' in call['body']
    assert 'createRequest' in call['body']['conferenceData']
    assert fabroom_env['emails'][-1]['event'] == 'auto_approved'


def test_approval_workflow_approve_and_reject(fabroom_env):
    client = fabroom_env['client']
    fake_google = fabroom_env['google']
    headers = fabroom_env['admin_headers']
    with fabroom_env['db_factory']() as db:
        room = _create_room(db, fabroom_env['calendar_id'], requires_approval=True)
        room_id = room.id

    s1, e1 = _future_slot(24, 60)
    r1 = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'User One',
            'requester_email': 'one@startup.vn',
            'organization_name': 'Team 1',
            'purpose': 'Pitching',
            'attendee_count': 5,
            'start_time': s1.isoformat(),
            'end_time': e1.isoformat(),
        },
    )
    assert r1.status_code == 201
    b1 = r1.json()
    assert b1['approval_status'] == 'pending'
    assert len(fake_google.insert_calls) == 0

    # Admin approves booking 1
    approve = client.post(f"/admin/bookings/{b1['booking_id']}/approve", headers=headers)
    assert approve.status_code == 200
    assert approve.json()['approval_status'] == 'approved'
    assert approve.json()['google_event_id'] == 'g_evt_001'
    assert len(fake_google.insert_calls) == 1

    # Booking 2 for reject path
    s2, e2 = _future_slot(48, 60)
    r2 = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'User Two',
            'requester_email': 'two@startup.vn',
            'organization_name': 'Team 2',
            'purpose': 'Internal event',
            'attendee_count': 5,
            'start_time': s2.isoformat(),
            'end_time': e2.isoformat(),
        },
    )
    assert r2.status_code == 201
    b2 = r2.json()

    reject = client.post(
        f"/admin/bookings/{b2['booking_id']}/reject",
        headers=headers,
        json={'reason': 'Reserved for VIP delegation'},
    )
    assert reject.status_code == 200
    assert reject.json()['approval_status'] == 'rejected'
    assert reject.json()['rejection_reason'] == 'Reserved for VIP delegation'
    assert len(fake_google.insert_calls) == 1  # Still 1, reject did not insert event


def test_cancel_booking_token_validation_and_google_delete(fabroom_env):
    client = fabroom_env['client']
    fake_google = fabroom_env['google']
    with fabroom_env['db_factory']() as db:
        room = _create_room(db, fabroom_env['calendar_id'], requires_approval=False)
        room_id = room.id

    start, end = _future_slot(24, 60)
    create = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Lan',
            'requester_email': 'lan@startup.vn',
            'organization_name': 'Lan Labs',
            'purpose': 'Review',
            'attendee_count': 2,
            'start_time': start.isoformat(),
            'end_time': end.isoformat(),
        },
    )
    assert create.status_code == 201
    token = create.json()['cancel_token']

    # Wrong token rejected
    bad = client.post(
        '/bookings/cancel',
        json={'email': 'lan@startup.vn', 'cancel_token': 'x' * 32},
    )
    assert bad.status_code == 403

    # Valid cancel deletes Google event
    ok = client.post(
        '/bookings/cancel',
        json={'email': 'LAN@startup.vn', 'cancel_token': token},
    )
    assert ok.status_code == 200
    assert ok.json()['approval_status'] == 'cancelled'
    assert len(fake_google.delete_calls) == 1
    assert fake_google.delete_calls[0]['event_id'] == 'g_evt_001'


def test_public_availability_never_leaks_event_metadata(fabroom_env):
    client = fabroom_env['client']
    fake_google = fabroom_env['google']
    with fabroom_env['db_factory']() as db:
        room = _create_room(db, fabroom_env['calendar_id'], requires_approval=False)
        room_id = room.id

    start, end = _future_slot(24, 60)
    client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Secret Exec',
            'requester_email': 'secret@corp.vn',
            'organization_name': 'TopSecret Inc',
            'purpose': 'Confidential M&A',
            'attendee_count': 2,
            'start_time': start.isoformat(),
            'end_time': end.isoformat(),
        },
    )
    fake_google.busy = [
        {
            'start': start + datetime.timedelta(hours=2),
            'end': end + datetime.timedelta(hours=2),
            'summary': 'Board Meeting SECRET',
            'description': 'Do not leak',
            'attendees': [{'email': 'ceo@corp.vn'}],
            'organizer': {'email': 'assistant@corp.vn'},
        }
    ]

    resp = client.get(
        f'/rooms/{room_id}/availability',
        params={
            'date': start.date().isoformat(),
            'timezone': 'Asia/Ho_Chi_Minh',
        },
    )
    assert resp.status_code == 200
    raw = resp.text
    forbidden_terms = (
        'Secret Exec',
        'secret@corp.vn',
        'TopSecret Inc',
        'Confidential M&A',
        'Board Meeting SECRET',
        'Do not leak',
        'ceo@corp.vn',
        'assistant@corp.vn',
    )
    for forbidden in forbidden_terms:
        assert forbidden not in raw

    payload = resp.json()
    assert payload['timezone'] == 'Asia/Ho_Chi_Minh'
    for slot in payload['slots']:
        assert set(slot.keys()) == {'start', 'end', 'status'}
        assert slot['status'] in ('free', 'busy')


def test_admin_endpoints_require_auth(fabroom_env):
    client = fabroom_env['client']
    assert client.get('/admin/rooms').status_code == 401
    assert client.get('/admin/bookings').status_code == 401
    assert client.get('/admin/google/status').status_code == 401
    assert client.post('/admin/rooms', json={}).status_code == 401


def test_meet_link_fallback_when_conference_fails(fabroom_env):
    client = fabroom_env['client']
    fake_google = fabroom_env['google']
    fake_google.fail_meet_once = True
    fake_google.insert_response = {'id': 'g_evt_fallback'}

    with fabroom_env['db_factory']() as db:
        room = _create_room(db, fabroom_env['calendar_id'], requires_approval=False)
        room_id = room.id

    start, end = _future_slot(24, 60)
    resp = client.post(
        '/bookings',
        json={
            'room_id': room_id,
            'requester_name': 'Fallback User',
            'requester_email': 'fb@startup.vn',
            'organization_name': 'FB Team',
            'purpose': 'Sync',
            'attendee_count': 2,
            'start_time': start.isoformat(),
            'end_time': end.isoformat(),
            'create_meet_link': True,
        },
    )
    assert resp.status_code == 201
    assert resp.json()['google_event_id'] == 'g_evt_fallback'
    assert resp.json()['meet_link'] is None
    assert len(fake_google.insert_calls) == 2
    assert fake_google.insert_calls[0]['conference_data_version'] == 1
    assert fake_google.insert_calls[1]['conference_data_version'] is None
