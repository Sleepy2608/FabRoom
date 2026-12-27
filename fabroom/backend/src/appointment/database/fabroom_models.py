"""FabRoom SQLAlchemy models extending the shared metadata Base."""

import datetime
import enum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from appointment.database.models import Base


class RoomStatus(enum.StrEnum):
    active = 'active'
    maintenance = 'maintenance'


class RoomBookingApprovalStatus(enum.StrEnum):
    auto_approved = 'auto_approved'
    pending = 'pending'
    approved = 'approved'
    rejected = 'rejected'
    cancelled = 'cancelled'


class RoomProfile(Base):
    __tablename__ = 'room_profiles'
    __table_args__ = (
        CheckConstraint('capacity > 0', name='ck_room_profiles_capacity_positive'),
        CheckConstraint('min_duration_minutes > 0', name='ck_room_profiles_min_duration_positive'),
        CheckConstraint('max_duration_minutes >= min_duration_minutes', name='ck_room_profiles_max_duration_gte_min'),
        CheckConstraint('buffer_minutes >= 0', name='ck_room_profiles_buffer_non_negative'),
        CheckConstraint('max_advance_days > 0', name='ck_room_profiles_max_advance_positive'),
        Index('ix_room_profiles_status_capacity', 'status', 'capacity'),
        Index('ix_room_profiles_floor_or_zone', 'floor_or_zone'),
    )

    id = Column(Integer, primary_key=True, index=True)
    calendar_id = Column(Integer, ForeignKey('calendars.id', ondelete='RESTRICT'), nullable=False, unique=True)
    schedule_id = Column(Integer, ForeignKey('schedules.id', ondelete='SET NULL'), nullable=True, index=True)

    name = Column(String(120), nullable=False, index=True)
    code = Column(String(40), nullable=False, unique=True, index=True)
    floor_or_zone = Column(String(120), nullable=False)
    capacity = Column(Integer, nullable=False)
    amenities = Column(JSON, nullable=False, default=list)
    status = Column(
        Enum(RoomStatus, name='room_status_enum', native_enum=False),
        nullable=False,
        default=RoomStatus.active,
        index=True,
    )
    image_url = Column(String(2048), nullable=True)
    description = Column(Text, nullable=True)
    requires_approval = Column(Boolean, nullable=False, default=False)
    min_duration_minutes = Column(Integer, nullable=False, default=30)
    max_duration_minutes = Column(Integer, nullable=False, default=240)
    buffer_minutes = Column(Integer, nullable=False, default=10)
    max_advance_days = Column(Integer, nullable=False, default=30)

    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.datetime.now(datetime.UTC),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.datetime.now(datetime.UTC),
        onupdate=lambda: datetime.datetime.now(datetime.UTC),
    )

    calendar = relationship('Calendar', lazy='joined')
    schedule = relationship('Schedule', lazy='joined')
    bookings = relationship('RoomBooking', back_populates='room', cascade='all,delete-orphan')

    def __str__(self):
        return f'RoomProfile({self.code}: {self.name})'


class RoomBooking(Base):
    __tablename__ = 'room_bookings'
    __table_args__ = (
        CheckConstraint('attendee_count > 0', name='ck_room_bookings_attendee_positive'),
        CheckConstraint('end_time > start_time', name='ck_room_bookings_time_range'),
        Index('ix_room_bookings_room_time', 'room_id', 'start_time', 'end_time'),
        Index('ix_room_bookings_status_start', 'approval_status', 'start_time'),
        Index('ix_room_bookings_requester_email', 'requester_email'),
    )

    id = Column(Integer, primary_key=True, index=True)
    room_id = Column(Integer, ForeignKey('room_profiles.id', ondelete='CASCADE'), nullable=False, index=True)
    appointment_id = Column(Integer, ForeignKey('appointments.id', ondelete='SET NULL'), nullable=True, index=True)
    google_event_id = Column(String(255), nullable=True, index=True)
    meet_link = Column(String(2048), nullable=True)

    requester_name = Column(String(120), nullable=False)
    requester_email = Column(String(255), nullable=False)
    organization_name = Column(String(200), nullable=False)
    purpose = Column(Text, nullable=False)
    attendee_count = Column(Integer, nullable=False)
    equipment_notes = Column(Text, nullable=True)

    start_time = Column(DateTime(timezone=True), nullable=False, index=True)
    end_time = Column(DateTime(timezone=True), nullable=False, index=True)

    approval_status = Column(
        Enum(RoomBookingApprovalStatus, name='room_booking_approval_status_enum', native_enum=False),
        nullable=False,
        default=RoomBookingApprovalStatus.pending,
        index=True,
    )
    rejection_reason = Column(Text, nullable=True)
    reviewed_by_subscriber_id = Column(Integer, ForeignKey('subscribers.id', ondelete='SET NULL'), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)

    cancel_token_hash = Column(String(64), nullable=False, unique=True, index=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.datetime.now(datetime.UTC),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.datetime.now(datetime.UTC),
        onupdate=lambda: datetime.datetime.now(datetime.UTC),
    )

    room = relationship('RoomProfile', back_populates='bookings')
    appointment = relationship('Appointment')
    reviewed_by = relationship('Subscriber')

    def __str__(self):
        return f'RoomBooking({self.id}: room={self.room_id}, status={self.approval_status})'
