"""Core business logic for FabRoom room management and booking orchestration."""

from contextlib import contextmanager
import datetime
import hashlib
import json
import logging
import os
import secrets
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException, status
from google.oauth2.credentials import Credentials
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from appointment.controller.apis.google_client import GoogleClient, SendUpdates
from appointment.controller.fabroom_mailer import send_booking_email
from appointment.database import models
from appointment.database.fabroom_models import RoomBooking, RoomBookingApprovalStatus, RoomProfile, RoomStatus
from appointment.database.fabroom_schemas import (
    AvailabilitySlotOut,
    BookingCancelIn,
    BookingCreateIn,
    CalendarOverviewOut,
    CalendarOverviewRoomOut,
    GoogleCalendarSummaryOut,
    GoogleStatusOut,
    RoomAvailabilityOut,
    RoomProfileCreate,
    RoomProfileUpdate,
)

logger = logging.getLogger(__name__)

LOCK_TTL_SECONDS = 15
LOCK_BLOCKING_TIMEOUT_SECONDS = 5

CONFIRMED_STATUSES = (
    RoomBookingApprovalStatus.auto_approved,
    RoomBookingApprovalStatus.approved,
)


def _hold_pending_slots() -> bool:
    return os.getenv('FABROOM_HOLD_PENDING_SLOTS', 'true').lower() == 'true'


def _blocking_statuses() -> tuple[RoomBookingApprovalStatus, ...]:
    if _hold_pending_slots():
        return (*CONFIRMED_STATUSES, RoomBookingApprovalStatus.pending)
    return CONFIRMED_STATUSES


def _ensure_utc(dt: datetime.datetime) -> datetime.datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.UTC)
    return dt.astimezone(datetime.UTC)


def _resolve_timezone(tz_name: str | None = None) -> ZoneInfo:
    target = tz_name or os.getenv('DEFAULT_DISPLAY_TIMEZONE', 'Asia/Ho_Chi_Minh')
    try:
        return ZoneInfo(target)
    except ZoneInfoNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f'Invalid timezone: {target}',
        )


def generate_cancel_token() -> tuple[str, str]:
    plain = secrets.token_urlsafe(32)
    return plain, hash_cancel_token(plain)


def hash_cancel_token(plain_token: str) -> str:
    return hashlib.sha256(plain_token.encode('utf-8')).hexdigest()


def _google_meet_enabled() -> bool:
    return os.getenv('GOOGLE_MEET_ENABLED', 'false').lower() == 'true'


@contextmanager
def room_booking_lock(redis_instance, room_id: int):
    """Acquire a short-lived Redis distributed lock per room when Redis is configured."""
    if redis_instance is None:
        yield
        return

    lock_key = f'fabroom:lock:room:{room_id}'
    lock = redis_instance.lock(lock_key, timeout=LOCK_TTL_SECONDS, blocking_timeout=LOCK_BLOCKING_TIMEOUT_SECONDS)
    acquired = lock.acquire(blocking=True)
    if not acquired:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='Room is currently being booked by another request. Please retry.',
        )
    try:
        yield
    finally:
        try:
            lock.release()
        except Exception:
            logger.warning('[fabroom_service] Failed to release lock %s cleanly', lock_key)


def _get_google_credentials_for_calendar(calendar: models.Calendar | None) -> Credentials | None:
    if not calendar or calendar.provider != models.CalendarProvider.google:
        return None
    ec = calendar.external_connection
    if not ec or not ec.token:
        return None
    try:
        token_info = json.loads(ec.token)
        return Credentials.from_authorized_user_info(token_info)
    except Exception:
        logger.exception('[fabroom_service] Failed to load Google credentials for calendar_id=%s', calendar.id)
        return None


def _google_busy_intervals(
    google_client: GoogleClient | None,
    calendar: models.Calendar | None,
    start_utc: datetime.datetime,
    end_utc: datetime.datetime,
) -> list[tuple[datetime.datetime, datetime.datetime]]:
    if not google_client or not calendar or calendar.provider != models.CalendarProvider.google:
        return []
    creds = _get_google_credentials_for_calendar(calendar)
    if not creds or not calendar.url:
        return []

    raw_busy = google_client.get_free_busy(
        [calendar.url],
        start_utc.isoformat().replace('+00:00', 'Z'),
        end_utc.isoformat().replace('+00:00', 'Z'),
        creds,
    )
    intervals: list[tuple[datetime.datetime, datetime.datetime]] = []
    for entry in raw_busy or []:
        b_start = entry.get('start')
        b_end = entry.get('end')
        if isinstance(b_start, datetime.datetime) and isinstance(b_end, datetime.datetime):
            intervals.append((_ensure_utc(b_start), _ensure_utc(b_end)))
    return intervals


def _has_db_conflict(
    db: Session,
    room: RoomProfile,
    start_utc: datetime.datetime,
    end_utc: datetime.datetime,
    exclude_booking_id: int | None = None,
) -> bool:
    buffer_delta = datetime.timedelta(minutes=room.buffer_minutes)
    buffered_start = start_utc - buffer_delta
    buffered_end = end_utc + buffer_delta

    query = db.query(RoomBooking).filter(
        RoomBooking.room_id == room.id,
        RoomBooking.approval_status.in_(_blocking_statuses()),
        RoomBooking.start_time < buffered_end,
        RoomBooking.end_time > buffered_start,
    )
    if exclude_booking_id is not None:
        query = query.filter(RoomBooking.id != exclude_booking_id)

    return db.query(query.exists()).scalar()


def _has_google_conflict(
    google_client: GoogleClient | None,
    room: RoomProfile,
    start_utc: datetime.datetime,
    end_utc: datetime.datetime,
) -> bool:
    buffer_delta = datetime.timedelta(minutes=room.buffer_minutes)
    buffered_start = start_utc - buffer_delta
    buffered_end = end_utc + buffer_delta
    busy_intervals = _google_busy_intervals(google_client, room.calendar, buffered_start, buffered_end)
    for b_start, b_end in busy_intervals:
        if b_start < buffered_end and b_end > buffered_start:
            return True
    return False


def _validate_booking_window(room: RoomProfile, start_utc: datetime.datetime, end_utc: datetime.datetime) -> None:
    now_utc = datetime.datetime.now(datetime.UTC)
    if start_utc < now_utc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail='Cannot book a time slot in the past.',
        )

    duration_minutes = (end_utc - start_utc).total_seconds() / 60.0
    if duration_minutes < room.min_duration_minutes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f'Booking duration must be at least {room.min_duration_minutes} minutes.',
        )
    if duration_minutes > room.max_duration_minutes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f'Booking duration cannot exceed {room.max_duration_minutes} minutes.',
        )

    max_allowed_start = now_utc + datetime.timedelta(days=room.max_advance_days)
    if start_utc > max_allowed_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f'Bookings cannot be made more than {room.max_advance_days} days in advance.',
        )


def _insert_google_event_for_booking(
    google_client: GoogleClient | None,
    room: RoomProfile,
    booking: RoomBooking,
    *,
    create_meet_link: bool = False,
) -> tuple[str | None, str | None]:
    if not google_client or not room.calendar or room.calendar.provider != models.CalendarProvider.google:
        return None, None
    creds = _get_google_credentials_for_calendar(room.calendar)
    if not creds:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail='Google Calendar credentials for this room are unavailable.',
        )

    body = {
        'summary': f'[FabRoom {room.code}] {booking.organization_name}',
        'description': (
            f'Requester: {booking.requester_name} ({booking.requester_email})\n'
            f'Organization: {booking.organization_name}\n'
            f'Attendees: {booking.attendee_count}\n'
            f'Purpose: {booking.purpose}\n'
            f'Equipment notes: {booking.equipment_notes or "None"}'
        ),
        'location': f'{room.name} - {room.floor_or_zone}',
        'start': {'dateTime': _ensure_utc(booking.start_time).isoformat().replace('+00:00', 'Z'), 'timeZone': 'UTC'},
        'end': {'dateTime': _ensure_utc(booking.end_time).isoformat().replace('+00:00', 'Z'), 'timeZone': 'UTC'},
        'attendees': [{'email': booking.requester_email, 'displayName': booking.requester_name}],
    }

    want_meet = create_meet_link and _google_meet_enabled()
    conference_version = None
    if want_meet:
        body['conferenceData'] = {
            'createRequest': {
                'requestId': str(uuid.uuid4()),
                'conferenceSolutionKey': {'type': 'hangoutsMeet'},
            }
        }
        conference_version = 1

    try:
        created = google_client.insert_event(
            room.calendar.url,
            body,
            creds,
            send_updates=SendUpdates.ALL,
            conference_data_version=conference_version,
        )
    except Exception as exc:
        if want_meet:
            logger.warning(
                '[fabroom_service] Google Meet creation failed for room=%s, retrying without conferenceData: %s',
                room.code,
                exc,
            )
            body.pop('conferenceData', None)
            created = google_client.insert_event(
                room.calendar.url,
                body,
                creds,
                send_updates=SendUpdates.ALL,
            )
        else:
            raise

    event_id = created.get('id') if isinstance(created, dict) else None
    meet_link = None
    if isinstance(created, dict):
        meet_link = created.get('hangoutLink')
        if not meet_link:
            conf = created.get('conferenceData') or {}
            for ep in conf.get('entryPoints') or []:
                if ep.get('entryPointType') == 'video' and ep.get('uri'):
                    meet_link = ep.get('uri')
                    break

    return event_id, meet_link


def _delete_google_event_for_booking(
    google_client: GoogleClient | None,
    room: RoomProfile,
    booking: RoomBooking,
) -> None:
    if not booking.google_event_id:
        return
    if not google_client or not room.calendar or room.calendar.provider != models.CalendarProvider.google:
        return
    creds = _get_google_credentials_for_calendar(room.calendar)
    if not creds:
        logger.warning('[fabroom_service] Missing Google credentials when deleting event %s', booking.google_event_id)
        return
    try:
        google_client.delete_event(
            room.calendar.url,
            booking.google_event_id,
            creds,
            send_updates=SendUpdates.NONE,
        )
    except Exception:
        logger.exception('[fabroom_service] Failed to delete Google event %s', booking.google_event_id)


def list_public_rooms(
    db: Session,
    *,
    capacity_min: int | None = None,
    amenity: str | None = None,
    room_status: RoomStatus | None = None,
    floor_or_zone: str | None = None,
    start_time: datetime.datetime | None = None,
    end_time: datetime.datetime | None = None,
    google_client: GoogleClient | None = None,
) -> list[RoomProfile]:
    query = db.query(RoomProfile)
    if capacity_min is not None:
        query = query.filter(RoomProfile.capacity >= capacity_min)
    if room_status is not None:
        query = query.filter(RoomProfile.status == room_status)
    if floor_or_zone:
        query = query.filter(RoomProfile.floor_or_zone.ilike(f'%{floor_or_zone.strip()}%'))

    rooms = query.order_by(RoomProfile.name.asc()).all()

    if amenity:
        target = amenity.strip().lower()
        rooms = [r for r in rooms if target in {str(a).strip().lower() for a in (r.amenities or [])}]

    if start_time is not None and end_time is not None:
        s_utc = _ensure_utc(start_time)
        e_utc = _ensure_utc(end_time)
        if e_utc <= s_utc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail='end_time must be after start_time.',
            )
        available = []
        for room in rooms:
            if room.status != RoomStatus.active:
                continue
            if not _has_db_conflict(db, room, s_utc, e_utc) and not _has_google_conflict(
                google_client, room, s_utc, e_utc
            ):
                available.append(room)
        rooms = available

    return rooms


def get_room_or_404(db: Session, room_id: int) -> RoomProfile:
    room = db.query(RoomProfile).filter(RoomProfile.id == room_id).first()
    if not room:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Room not found.')
    return room


def get_room_availability(
    db: Session,
    room_id: int,
    *,
    date: datetime.date | None = None,
    start_time: datetime.datetime | None = None,
    end_time: datetime.datetime | None = None,
    timezone_name: str | None = None,
    google_client: GoogleClient | None = None,
) -> RoomAvailabilityOut:
    """Return ONLY sanitized free/busy intervals. Never expose event titles, descriptions, or attendees."""
    room = get_room_or_404(db, room_id)
    tz = _resolve_timezone(timezone_name)

    if start_time and end_time:
        range_start_utc = _ensure_utc(start_time)
        range_end_utc = _ensure_utc(end_time)
        if range_end_utc <= range_start_utc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail='end_time must be after start_time.',
            )
    else:
        target_date = date or datetime.datetime.now(tz).date()
        local_start = datetime.datetime(target_date.year, target_date.month, target_date.day, 0, 0, tzinfo=tz)
        local_end = local_start + datetime.timedelta(days=1)
        range_start_utc = local_start.astimezone(datetime.UTC)
        range_end_utc = local_end.astimezone(datetime.UTC)

    buffer_delta = datetime.timedelta(minutes=room.buffer_minutes)
    busy_intervals: list[tuple[datetime.datetime, datetime.datetime]] = []

    db_bookings = (
        db.query(RoomBooking)
        .filter(
            RoomBooking.room_id == room.id,
            RoomBooking.approval_status.in_(_blocking_statuses()),
            RoomBooking.start_time < range_end_utc + buffer_delta,
            RoomBooking.end_time > range_start_utc - buffer_delta,
        )
        .all()
    )
    for b in db_bookings:
        busy_intervals.append((_ensure_utc(b.start_time) - buffer_delta, _ensure_utc(b.end_time) + buffer_delta))

    busy_intervals.extend(_google_busy_intervals(google_client, room.calendar, range_start_utc, range_end_utc))

    # Clamp and merge busy intervals so internal event boundaries are merged cleanly
    clamped = sorted(
        (max(s, range_start_utc), min(e, range_end_utc))
        for s, e in busy_intervals
        if e > range_start_utc and s < range_end_utc
    )
    merged: list[tuple[datetime.datetime, datetime.datetime]] = []
    for s, e in clamped:
        if not merged or s > merged[-1][1]:
            merged.append((s, e))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))

    slots: list[AvailabilitySlotOut] = []
    cursor = range_start_utc
    for b_start, b_end in merged:
        if b_start > cursor:
            slots.append(
                AvailabilitySlotOut(
                    start=cursor.astimezone(tz),
                    end=b_start.astimezone(tz),
                    status='free',
                )
            )
        slots.append(
            AvailabilitySlotOut(
                start=b_start.astimezone(tz),
                end=b_end.astimezone(tz),
                status='busy',
            )
        )
        cursor = b_end

    if cursor < range_end_utc:
        slots.append(
            AvailabilitySlotOut(
                start=cursor.astimezone(tz),
                end=range_end_utc.astimezone(tz),
                status='free',
            )
        )

    return RoomAvailabilityOut(
        room_id=room.id,
        room_code=room.code,
        room_name=room.name,
        timezone=tz.key,
        range_start=range_start_utc.astimezone(tz),
        range_end=range_end_utc.astimezone(tz),
        slots=slots,
    )


def create_booking(
    db: Session,
    payload: BookingCreateIn,
    *,
    redis_instance=None,
    google_client: GoogleClient | None = None,
) -> tuple[RoomBooking, RoomProfile, str]:
    room = get_room_or_404(db, payload.room_id)
    if room.status != RoomStatus.active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='This room is currently under maintenance and cannot be booked.',
        )

    if payload.attendee_count > room.capacity:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f'attendee_count ({payload.attendee_count}) exceeds room capacity ({room.capacity}).',
        )

    start_utc = _ensure_utc(payload.start_time)
    end_utc = _ensure_utc(payload.end_time)
    _validate_booking_window(room, start_utc, end_utc)

    plain_token, token_hash = generate_cancel_token()

    with room_booking_lock(redis_instance, room.id):
        if _has_db_conflict(db, room, start_utc, end_utc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='Selected time slot conflicts with an existing booking (including buffer time).',
            )
        if _has_google_conflict(google_client, room, start_utc, end_utc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='Selected time slot is busy on Google Calendar.',
            )

        initial_status = (
            RoomBookingApprovalStatus.pending if room.requires_approval else RoomBookingApprovalStatus.auto_approved
        )
        booking = RoomBooking(
            room_id=room.id,
            requester_name=payload.requester_name.strip(),
            requester_email=payload.requester_email.strip().lower(),
            organization_name=payload.organization_name.strip(),
            purpose=payload.purpose.strip(),
            attendee_count=payload.attendee_count,
            equipment_notes=payload.equipment_notes.strip() if payload.equipment_notes else None,
            start_time=start_utc,
            end_time=end_utc,
            approval_status=initial_status,
            cancel_token_hash=token_hash,
        )

        db.add(booking)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='Selected time slot is already booked.',
            )

        if not room.requires_approval:
            try:
                event_id, meet_link = _insert_google_event_for_booking(
                    google_client,
                    room,
                    booking,
                    create_meet_link=payload.create_meet_link,
                )
                booking.google_event_id = event_id
                booking.meet_link = meet_link
            except HTTPException:
                db.rollback()
                raise
            except Exception as exc:
                db.rollback()
                logger.exception('[fabroom_service] Google Calendar insert failed for booking room=%s', room.code)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f'Failed to synchronize booking with Google Calendar: {exc}',
                )

        db.commit()
        db.refresh(booking)

    send_booking_email(
        booking.approval_status.value,
        booking,
        room,
        cancel_token=plain_token,
    )
    return booking, room, plain_token


def cancel_booking_public(
    db: Session,
    payload: BookingCancelIn,
    *,
    google_client: GoogleClient | None = None,
) -> RoomBooking:
    token_hash = hash_cancel_token(payload.cancel_token)
    query = db.query(RoomBooking).filter(
        RoomBooking.requester_email == payload.email.lower(),
        RoomBooking.cancel_token_hash == token_hash,
    )
    if payload.booking_id is not None:
        query = query.filter(RoomBooking.id == payload.booking_id)

    booking = query.first()
    if not booking:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='Invalid email or cancel_token.',
        )

    if booking.approval_status in (RoomBookingApprovalStatus.cancelled, RoomBookingApprovalStatus.rejected):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'Booking is already {booking.approval_status.value}.',
        )

    room = get_room_or_404(db, booking.room_id)
    _delete_google_event_for_booking(google_client, room, booking)

    booking.approval_status = RoomBookingApprovalStatus.cancelled
    booking.cancelled_at = datetime.datetime.now(datetime.UTC)
    db.add(booking)
    db.commit()
    db.refresh(booking)

    send_booking_email('cancelled', booking, room)
    return booking


def create_room_admin(db: Session, payload: RoomProfileCreate) -> RoomProfile:
    calendar = db.query(models.Calendar).filter(models.Calendar.id == payload.calendar_id).first()
    if not calendar:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Calendar not found.')

    if payload.schedule_id is not None:
        schedule = db.query(models.Schedule).filter(models.Schedule.id == payload.schedule_id).first()
        if not schedule:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Schedule not found.')

    room = RoomProfile(**payload.model_dump())
    db.add(room)
    try:
        db.commit()
        db.refresh(room)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='A room with the same code or calendar_id already exists.',
        )
    return room


def update_room_admin(db: Session, room_id: int, payload: RoomProfileUpdate) -> RoomProfile:
    room = get_room_or_404(db, room_id)
    updates = payload.model_dump(exclude_unset=True)

    new_min = updates.get('min_duration_minutes', room.min_duration_minutes)
    new_max = updates.get('max_duration_minutes', room.max_duration_minutes)
    if new_max < new_min:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail='max_duration_minutes must be >= min_duration_minutes.',
        )

    for key, value in updates.items():
        setattr(room, key, value)

    db.add(room)
    try:
        db.commit()
        db.refresh(room)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='Updated code or calendar_id conflicts with an existing room.',
        )
    return room


def delete_room_admin(db: Session, room_id: int) -> None:
    room = get_room_or_404(db, room_id)
    db.delete(room)
    db.commit()


def approve_booking_admin(
    db: Session,
    booking_id: int,
    admin: models.Subscriber,
    *,
    create_meet_link: bool = False,
    redis_instance=None,
    google_client: GoogleClient | None = None,
) -> RoomBooking:
    booking = db.query(RoomBooking).filter(RoomBooking.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Booking not found.')

    if booking.approval_status != RoomBookingApprovalStatus.pending:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'Only pending bookings can be approved (current: {booking.approval_status.value}).',
        )

    room = get_room_or_404(db, booking.room_id)
    start_utc = _ensure_utc(booking.start_time)
    end_utc = _ensure_utc(booking.end_time)

    with room_booking_lock(redis_instance, room.id):
        if _has_db_conflict(db, room, start_utc, end_utc, exclude_booking_id=booking.id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='Time slot conflicts with another booking (including buffer time).',
            )
        if _has_google_conflict(google_client, room, start_utc, end_utc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='Time slot is busy on Google Calendar.',
            )

        try:
            event_id, meet_link = _insert_google_event_for_booking(
                google_client,
                room,
                booking,
                create_meet_link=create_meet_link,
            )
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception('[fabroom_service] Google insert failed while approving booking %s', booking.id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f'Failed to create Google Calendar event: {exc}',
            )

        booking.google_event_id = event_id
        booking.meet_link = meet_link
        booking.approval_status = RoomBookingApprovalStatus.approved
        booking.reviewed_by_subscriber_id = admin.id
        booking.reviewed_at = datetime.datetime.now(datetime.UTC)
        db.add(booking)
        try:
            db.commit()
            db.refresh(booking)
        except IntegrityError:
            db.rollback()
            _delete_google_event_for_booking(google_client, room, booking)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='Time slot is already booked.',
            )

    send_booking_email('approved', booking, room)
    return booking


def reject_booking_admin(
    db: Session,
    booking_id: int,
    admin: models.Subscriber,
    reason: str,
) -> RoomBooking:
    booking = db.query(RoomBooking).filter(RoomBooking.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Booking not found.')

    if booking.approval_status != RoomBookingApprovalStatus.pending:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'Only pending bookings can be rejected (current: {booking.approval_status.value}).',
        )

    room = get_room_or_404(db, booking.room_id)
    booking.approval_status = RoomBookingApprovalStatus.rejected
    booking.rejection_reason = reason.strip()
    booking.reviewed_by_subscriber_id = admin.id
    booking.reviewed_at = datetime.datetime.now(datetime.UTC)
    db.add(booking)
    db.commit()
    db.refresh(booking)

    send_booking_email('rejected', booking, room, reason=booking.rejection_reason)
    return booking


def cancel_booking_admin(
    db: Session,
    booking_id: int,
    admin: models.Subscriber,
    *,
    google_client: GoogleClient | None = None,
) -> RoomBooking:
    booking = db.query(RoomBooking).filter(RoomBooking.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Booking not found.')

    if booking.approval_status in (RoomBookingApprovalStatus.cancelled, RoomBookingApprovalStatus.rejected):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'Booking is already {booking.approval_status.value}.',
        )

    room = get_room_or_404(db, booking.room_id)
    _delete_google_event_for_booking(google_client, room, booking)

    booking.approval_status = RoomBookingApprovalStatus.cancelled
    booking.cancelled_at = datetime.datetime.now(datetime.UTC)
    booking.reviewed_by_subscriber_id = admin.id
    booking.reviewed_at = datetime.datetime.now(datetime.UTC)
    db.add(booking)
    db.commit()
    db.refresh(booking)

    send_booking_email('cancelled', booking, room)
    return booking


def get_calendar_overview(
    db: Session,
    start_time: datetime.datetime,
    end_time: datetime.datetime,
    timezone_name: str | None = None,
) -> CalendarOverviewOut:
    tz = _resolve_timezone(timezone_name)
    s_utc = _ensure_utc(start_time)
    e_utc = _ensure_utc(end_time)
    if e_utc <= s_utc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail='end_time must be after start_time.',
        )

    rooms = db.query(RoomProfile).order_by(RoomProfile.name.asc()).all()
    bookings = (
        db.query(RoomBooking)
        .filter(and_(RoomBooking.start_time < e_utc, RoomBooking.end_time > s_utc))
        .order_by(RoomBooking.start_time.asc())
        .all()
    )

    by_room: dict[int, list[RoomBooking]] = {}
    for b in bookings:
        by_room.setdefault(b.room_id, []).append(b)

    return CalendarOverviewOut(
        start_time=s_utc.astimezone(tz),
        end_time=e_utc.astimezone(tz),
        timezone=tz.key,
        rooms=[
            CalendarOverviewRoomOut(
                room_id=r.id,
                room_name=r.name,
                room_code=r.code,
                status=r.status,
                bookings=[serialize_booking_admin(b, r) for b in by_room.get(r.id, [])],
            )
            for r in rooms
        ],
    )


def get_google_status(db: Session, admin: models.Subscriber) -> GoogleStatusOut:
    google_conn = admin.get_external_connection(models.ExternalConnectionType.google)
    if not google_conn:
        return GoogleStatusOut(connected=False, calendars=[])

    calendars = (
        db.query(models.Calendar)
        .filter(
            models.Calendar.owner_id == admin.id,
            or_(
                models.Calendar.provider == models.CalendarProvider.google,
                models.Calendar.external_connection_id == google_conn.id,
            ),
        )
        .all()
    )
    rooms_by_cal = {r.calendar_id: r for r in db.query(RoomProfile).all()}

    items = []
    for cal in calendars:
        room = rooms_by_cal.get(cal.id)
        channel = cal.google_channel
        items.append(
            GoogleCalendarSummaryOut(
                calendar_id=cal.id,
                title=cal.title,
                external_calendar_id=cal.url,
                connected=bool(cal.connected),
                linked_room_id=room.id if room else None,
                linked_room_code=room.code if room else None,
                watch_channel_id=channel.channel_id if channel else None,
                watch_expiration=channel.expiration if channel else None,
            )
        )

    return GoogleStatusOut(
        connected=True,
        account_email=google_conn.name,
        connection_status=google_conn.status.value if google_conn.status else None,
        calendars=items,
    )


def serialize_booking_admin(booking: RoomBooking, room: RoomProfile | None = None) -> dict:
    r = room or booking.room
    return {
        'id': booking.id,
        'room_id': booking.room_id,
        'room_name': r.name if r else None,
        'room_code': r.code if r else None,
        'appointment_id': booking.appointment_id,
        'google_event_id': booking.google_event_id,
        'meet_link': booking.meet_link,
        'requester_name': booking.requester_name,
        'requester_email': booking.requester_email,
        'organization_name': booking.organization_name,
        'purpose': booking.purpose,
        'attendee_count': booking.attendee_count,
        'equipment_notes': booking.equipment_notes,
        'start_time': _ensure_utc(booking.start_time),
        'end_time': _ensure_utc(booking.end_time),
        'approval_status': booking.approval_status,
        'rejection_reason': booking.rejection_reason,
        'reviewed_by_subscriber_id': booking.reviewed_by_subscriber_id,
        'reviewed_at': _ensure_utc(booking.reviewed_at) if booking.reviewed_at else None,
        'cancelled_at': _ensure_utc(booking.cancelled_at) if booking.cancelled_at else None,
        'created_at': _ensure_utc(booking.created_at),
        'updated_at': _ensure_utc(booking.updated_at),
    }
