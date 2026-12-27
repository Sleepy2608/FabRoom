"""Pydantic schemas for FabRoom public and admin APIs."""

import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from .fabroom_models import RoomBookingApprovalStatus, RoomStatus


class RoomProfileBase(BaseModel):
    calendar_id: int = Field(..., gt=0)
    schedule_id: int | None = Field(default=None, gt=0)
    name: str = Field(..., min_length=1, max_length=120)
    code: str = Field(..., min_length=1, max_length=40)
    floor_or_zone: str = Field(..., min_length=1, max_length=120)
    capacity: int = Field(..., gt=0, le=500)
    amenities: list[str] = Field(default_factory=list)
    status: RoomStatus = Field(default=RoomStatus.active)
    image_url: str | None = Field(default=None, max_length=2048)
    description: str | None = Field(default=None, max_length=2000)
    requires_approval: bool = False
    min_duration_minutes: int = Field(default=30, gt=0, le=1440)
    max_duration_minutes: int = Field(default=240, gt=0, le=1440)
    buffer_minutes: int = Field(default=10, ge=0, le=240)
    max_advance_days: int = Field(default=30, gt=0, le=365)

    @field_validator('amenities')
    @classmethod
    def normalize_amenities(cls, value: list[str]) -> list[str]:
        return sorted({item.strip().lower() for item in value if item and item.strip()})

    @field_validator('code')
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode='after')
    def check_durations(self):
        if self.max_duration_minutes < self.min_duration_minutes:
            raise ValueError('max_duration_minutes must be >= min_duration_minutes')
        return self


class RoomProfileCreate(RoomProfileBase):
    pass


class RoomProfileUpdate(BaseModel):
    calendar_id: int | None = Field(default=None, gt=0)
    schedule_id: int | None = Field(default=None, gt=0)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    code: str | None = Field(default=None, min_length=1, max_length=40)
    floor_or_zone: str | None = Field(default=None, min_length=1, max_length=120)
    capacity: int | None = Field(default=None, gt=0, le=500)
    amenities: list[str] | None = None
    status: RoomStatus | None = None
    image_url: str | None = Field(default=None, max_length=2048)
    description: str | None = Field(default=None, max_length=2000)
    requires_approval: bool | None = None
    min_duration_minutes: int | None = Field(default=None, gt=0, le=1440)
    max_duration_minutes: int | None = Field(default=None, gt=0, le=1440)
    buffer_minutes: int | None = Field(default=None, ge=0, le=240)
    max_advance_days: int | None = Field(default=None, gt=0, le=365)

    @field_validator('amenities')
    @classmethod
    def normalize_amenities(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return sorted({item.strip().lower() for item in value if item and item.strip()})

    @field_validator('code')
    @classmethod
    def normalize_code(cls, value: str | None) -> str | None:
        return value.strip().upper() if value is not None else None


class RoomStatusPatch(BaseModel):
    status: RoomStatus


class RoomPublicOut(BaseModel):
    """Sanitized room representation for unauthenticated clients."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str
    floor_or_zone: str
    capacity: int
    amenities: list[str]
    status: RoomStatus
    image_url: str | None = None
    description: str | None = None
    requires_approval: bool
    min_duration_minutes: int
    max_duration_minutes: int
    buffer_minutes: int
    max_advance_days: int


class RoomAdminOut(RoomPublicOut):
    calendar_id: int
    schedule_id: int | None = None
    created_at: datetime.datetime
    updated_at: datetime.datetime


class AvailabilitySlotOut(BaseModel):
    """Public-safe slot interval with zero internal event metadata."""

    start: datetime.datetime
    end: datetime.datetime
    status: Literal['free', 'busy']


class RoomAvailabilityOut(BaseModel):
    room_id: int
    room_code: str
    room_name: str
    timezone: str
    range_start: datetime.datetime
    range_end: datetime.datetime
    slots: list[AvailabilitySlotOut]


class BookingCreateIn(BaseModel):
    room_id: int = Field(..., gt=0)
    requester_name: str = Field(..., min_length=1, max_length=120)
    requester_email: EmailStr
    organization_name: str = Field(..., min_length=1, max_length=200)
    purpose: str = Field(..., min_length=1, max_length=1000)
    attendee_count: int = Field(..., gt=0, le=500)
    equipment_notes: str | None = Field(default=None, max_length=1000)
    start_time: datetime.datetime
    end_time: datetime.datetime
    create_meet_link: bool = False

    @field_validator('requester_email')
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @model_validator(mode='after')
    def check_time_order(self):
        start = self.start_time if self.start_time.tzinfo else self.start_time.replace(tzinfo=datetime.UTC)
        end = self.end_time if self.end_time.tzinfo else self.end_time.replace(tzinfo=datetime.UTC)
        if end <= start:
            raise ValueError('end_time must be after start_time')
        self.start_time = start.astimezone(datetime.UTC)
        self.end_time = end.astimezone(datetime.UTC)
        return self


class BookingCreateOut(BaseModel):
    booking_id: int
    room_id: int
    room_name: str
    approval_status: RoomBookingApprovalStatus
    start_time: datetime.datetime
    end_time: datetime.datetime
    meet_link: str | None = None
    google_event_id: str | None = None
    cancel_token: str
    message: str


class BookingCancelIn(BaseModel):
    email: EmailStr
    cancel_token: str = Field(..., min_length=16, max_length=256)
    booking_id: int | None = Field(default=None, gt=0)

    @field_validator('email')
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class BookingCancelOut(BaseModel):
    booking_id: int
    approval_status: RoomBookingApprovalStatus
    cancelled_at: datetime.datetime
    message: str


class BookingRejectIn(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)


class BookingAdminOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    room_id: int
    room_name: str | None = None
    room_code: str | None = None
    appointment_id: int | None = None
    google_event_id: str | None = None
    meet_link: str | None = None
    requester_name: str
    requester_email: str
    organization_name: str
    purpose: str
    attendee_count: int
    equipment_notes: str | None = None
    start_time: datetime.datetime
    end_time: datetime.datetime
    approval_status: RoomBookingApprovalStatus
    rejection_reason: str | None = None
    reviewed_by_subscriber_id: int | None = None
    reviewed_at: datetime.datetime | None = None
    cancelled_at: datetime.datetime | None = None
    created_at: datetime.datetime
    updated_at: datetime.datetime


class CalendarOverviewRoomOut(BaseModel):
    room_id: int
    room_name: str
    room_code: str
    status: RoomStatus
    bookings: list[BookingAdminOut]


class CalendarOverviewOut(BaseModel):
    start_time: datetime.datetime
    end_time: datetime.datetime
    timezone: str
    rooms: list[CalendarOverviewRoomOut]


class GoogleCalendarSummaryOut(BaseModel):
    calendar_id: int
    title: str | None = None
    external_calendar_id: str | None = None
    connected: bool
    linked_room_id: int | None = None
    linked_room_code: str | None = None
    watch_channel_id: str | None = None
    watch_expiration: datetime.datetime | None = None


class GoogleStatusOut(BaseModel):
    connected: bool
    account_email: str | None = None
    connection_status: str | None = None
    calendars: list[GoogleCalendarSummaryOut]
