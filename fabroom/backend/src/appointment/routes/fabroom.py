"""FastAPI routes for FabRoom public booking and admin operations."""

import datetime

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from appointment.controller import fabroom_service
from appointment.controller.apis.google_client import GoogleClient
from appointment.database import models
from appointment.database.fabroom_models import RoomBooking, RoomBookingApprovalStatus, RoomProfile, RoomStatus
from appointment.database.fabroom_schemas import (
    BookingAdminOut,
    BookingCancelIn,
    BookingCancelOut,
    BookingCreateIn,
    BookingCreateOut,
    BookingRejectIn,
    CalendarOverviewOut,
    GoogleStatusOut,
    RoomAdminOut,
    RoomAvailabilityOut,
    RoomProfileCreate,
    RoomProfileUpdate,
    RoomPublicOut,
    RoomStatusPatch,
)
from appointment.dependencies.auth import get_admin_subscriber
from appointment.dependencies.database import get_db, get_redis
from appointment.dependencies.google import get_google_client

router = APIRouter(tags=['FabRoom Public'])
admin_router = APIRouter(prefix='/admin', tags=['FabRoom Admin'])


def _optional_google_client(client: GoogleClient | None = Depends(get_google_client)) -> GoogleClient | None:
    return client


# ---------------------------------------------------------------------------
# Public endpoints (no JWT required)
# ---------------------------------------------------------------------------


@router.get('/rooms', response_model=list[RoomPublicOut])
def list_rooms(
    capacity_min: int | None = Query(default=None, gt=0),
    amenity: str | None = Query(default=None),
    room_status: RoomStatus | None = Query(default=None, alias='status'),
    floor_or_zone: str | None = Query(default=None),
    start_time: datetime.datetime | None = Query(default=None),
    end_time: datetime.datetime | None = Query(default=None),
    db: Session = Depends(get_db),
    google_client: GoogleClient | None = Depends(_optional_google_client),
):
    return fabroom_service.list_public_rooms(
        db,
        capacity_min=capacity_min,
        amenity=amenity,
        room_status=room_status,
        floor_or_zone=floor_or_zone,
        start_time=start_time,
        end_time=end_time,
        google_client=google_client,
    )


@router.get('/rooms/{room_id}', response_model=RoomPublicOut)
def get_room_detail(room_id: int, db: Session = Depends(get_db)):
    return fabroom_service.get_room_or_404(db, room_id)


@router.get('/rooms/{room_id}/availability', response_model=RoomAvailabilityOut)
def get_room_availability(
    room_id: int,
    date: datetime.date | None = Query(default=None),
    start_time: datetime.datetime | None = Query(default=None),
    end_time: datetime.datetime | None = Query(default=None),
    timezone: str = Query(default='Asia/Ho_Chi_Minh'),
    db: Session = Depends(get_db),
    google_client: GoogleClient | None = Depends(_optional_google_client),
):
    return fabroom_service.get_room_availability(
        db,
        room_id,
        date=date,
        start_time=start_time,
        end_time=end_time,
        timezone_name=timezone,
        google_client=google_client,
    )


@router.post('/bookings', response_model=BookingCreateOut, status_code=status.HTTP_201_CREATED)
def create_booking(
    payload: BookingCreateIn,
    db: Session = Depends(get_db),
    redis_instance=Depends(get_redis),
    google_client: GoogleClient | None = Depends(_optional_google_client),
):
    booking, room, cancel_token = fabroom_service.create_booking(
        db,
        payload,
        redis_instance=redis_instance,
        google_client=google_client,
    )
    msg = (
        'Booking confirmed and synced to Google Calendar.'
        if booking.approval_status == RoomBookingApprovalStatus.auto_approved
        else 'Booking request submitted and pending admin approval.'
    )
    return BookingCreateOut(
        booking_id=booking.id,
        room_id=room.id,
        room_name=room.name,
        approval_status=booking.approval_status,
        start_time=fabroom_service._ensure_utc(booking.start_time),
        end_time=fabroom_service._ensure_utc(booking.end_time),
        meet_link=booking.meet_link,
        google_event_id=booking.google_event_id,
        cancel_token=cancel_token,
        message=msg,
    )


@router.post('/bookings/cancel', response_model=BookingCancelOut)
def cancel_booking(
    payload: BookingCancelIn,
    db: Session = Depends(get_db),
    google_client: GoogleClient | None = Depends(_optional_google_client),
):
    booking = fabroom_service.cancel_booking_public(db, payload, google_client=google_client)
    return BookingCancelOut(
        booking_id=booking.id,
        approval_status=booking.approval_status,
        cancelled_at=fabroom_service._ensure_utc(booking.cancelled_at),
        message='Booking cancelled successfully.',
    )


# ---------------------------------------------------------------------------
# Admin endpoints (Bearer JWT + APP_ADMIN_ALLOW_LIST required)
# ---------------------------------------------------------------------------


@admin_router.get('/rooms', response_model=list[RoomAdminOut])
def admin_list_rooms(
    db: Session = Depends(get_db),
    _admin: models.Subscriber = Depends(get_admin_subscriber),
):
    return db.query(RoomProfile).order_by(RoomProfile.id.asc()).all()


@admin_router.post('/rooms', response_model=RoomAdminOut, status_code=status.HTTP_201_CREATED)
def admin_create_room(
    payload: RoomProfileCreate,
    db: Session = Depends(get_db),
    _admin: models.Subscriber = Depends(get_admin_subscriber),
):
    return fabroom_service.create_room_admin(db, payload)


@admin_router.put('/rooms/{room_id}', response_model=RoomAdminOut)
def admin_update_room(
    room_id: int,
    payload: RoomProfileUpdate,
    db: Session = Depends(get_db),
    _admin: models.Subscriber = Depends(get_admin_subscriber),
):
    return fabroom_service.update_room_admin(db, room_id, payload)


@admin_router.patch('/rooms/{room_id}/status', response_model=RoomAdminOut)
def admin_patch_room_status(
    room_id: int,
    payload: RoomStatusPatch,
    db: Session = Depends(get_db),
    _admin: models.Subscriber = Depends(get_admin_subscriber),
):
    return fabroom_service.update_room_admin(db, room_id, RoomProfileUpdate(status=payload.status))


@admin_router.delete('/rooms/{room_id}', status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_room(
    room_id: int,
    db: Session = Depends(get_db),
    _admin: models.Subscriber = Depends(get_admin_subscriber),
):
    fabroom_service.delete_room_admin(db, room_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.get('/bookings', response_model=list[BookingAdminOut])
def admin_list_bookings(
    room_id: int | None = Query(default=None, gt=0),
    approval_status: RoomBookingApprovalStatus | None = Query(default=None),
    start_time: datetime.datetime | None = Query(default=None),
    end_time: datetime.datetime | None = Query(default=None),
    requester_email: str | None = Query(default=None),
    db: Session = Depends(get_db),
    _admin: models.Subscriber = Depends(get_admin_subscriber),
):
    query = db.query(RoomBooking)
    if room_id is not None:
        query = query.filter(RoomBooking.room_id == room_id)
    if approval_status is not None:
        query = query.filter(RoomBooking.approval_status == approval_status)
    if start_time is not None:
        query = query.filter(RoomBooking.end_time >= fabroom_service._ensure_utc(start_time))
    if end_time is not None:
        query = query.filter(RoomBooking.start_time <= fabroom_service._ensure_utc(end_time))
    if requester_email:
        query = query.filter(RoomBooking.requester_email == requester_email.strip().lower())

    rows = query.order_by(RoomBooking.start_time.desc()).all()
    return [fabroom_service.serialize_booking_admin(b) for b in rows]


@admin_router.post('/bookings/{booking_id}/approve', response_model=BookingAdminOut)
def admin_approve_booking(
    booking_id: int,
    create_meet_link: bool = Query(default=False),
    db: Session = Depends(get_db),
    redis_instance=Depends(get_redis),
    google_client: GoogleClient | None = Depends(_optional_google_client),
    admin: models.Subscriber = Depends(get_admin_subscriber),
):
    booking = fabroom_service.approve_booking_admin(
        db,
        booking_id,
        admin,
        create_meet_link=create_meet_link,
        redis_instance=redis_instance,
        google_client=google_client,
    )
    return fabroom_service.serialize_booking_admin(booking)


@admin_router.post('/bookings/{booking_id}/reject', response_model=BookingAdminOut)
def admin_reject_booking(
    booking_id: int,
    payload: BookingRejectIn,
    db: Session = Depends(get_db),
    admin: models.Subscriber = Depends(get_admin_subscriber),
):
    booking = fabroom_service.reject_booking_admin(db, booking_id, admin, payload.reason)
    return fabroom_service.serialize_booking_admin(booking)


@admin_router.post('/bookings/{booking_id}/cancel', response_model=BookingAdminOut)
def admin_cancel_booking(
    booking_id: int,
    db: Session = Depends(get_db),
    google_client: GoogleClient | None = Depends(_optional_google_client),
    admin: models.Subscriber = Depends(get_admin_subscriber),
):
    booking = fabroom_service.cancel_booking_admin(db, booking_id, admin, google_client=google_client)
    return fabroom_service.serialize_booking_admin(booking)


@admin_router.get('/calendar/overview', response_model=CalendarOverviewOut)
def admin_calendar_overview(
    start_time: datetime.datetime = Query(...),
    end_time: datetime.datetime = Query(...),
    timezone: str = Query(default='Asia/Ho_Chi_Minh'),
    db: Session = Depends(get_db),
    _admin: models.Subscriber = Depends(get_admin_subscriber),
):
    return fabroom_service.get_calendar_overview(db, start_time, end_time, timezone_name=timezone)


@admin_router.get('/google/status', response_model=GoogleStatusOut)
def admin_google_status(
    db: Session = Depends(get_db),
    admin: models.Subscriber = Depends(get_admin_subscriber),
):
    return fabroom_service.get_google_status(db, admin)
