"""add fabroom room_profiles and room_bookings tables

Revision ID: f1a2b3c4d5e6
Revises: e0edc48b1a2d
Create Date: 2026-12-27 18:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'f1a2b3c4d5e6'
down_revision = 'e0edc48b1a2d'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    op.create_table(
        'room_profiles',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('calendar_id', sa.Integer(), sa.ForeignKey('calendars.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('schedule_id', sa.Integer(), sa.ForeignKey('schedules.id', ondelete='SET NULL'), nullable=True),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('code', sa.String(length=40), nullable=False),
        sa.Column('floor_or_zone', sa.String(length=120), nullable=False),
        sa.Column('capacity', sa.Integer(), nullable=False),
        sa.Column('amenities', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='active'),
        sa.Column('image_url', sa.String(length=2048), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('requires_approval', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('min_duration_minutes', sa.Integer(), nullable=False, server_default='30'),
        sa.Column('max_duration_minutes', sa.Integer(), nullable=False, server_default='240'),
        sa.Column('buffer_minutes', sa.Integer(), nullable=False, server_default='10'),
        sa.Column('max_advance_days', sa.Integer(), nullable=False, server_default='30'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('time_created', sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column('time_updated', sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.UniqueConstraint('calendar_id', name='uq_room_profiles_calendar_id'),
        sa.UniqueConstraint('code', name='uq_room_profiles_code'),
        sa.CheckConstraint('capacity > 0', name='ck_room_profiles_capacity_positive'),
        sa.CheckConstraint('min_duration_minutes > 0', name='ck_room_profiles_min_duration_positive'),
        sa.CheckConstraint('max_duration_minutes >= min_duration_minutes', name='ck_room_profiles_max_duration_gte_min'),
        sa.CheckConstraint('buffer_minutes >= 0', name='ck_room_profiles_buffer_non_negative'),
        sa.CheckConstraint('max_advance_days > 0', name='ck_room_profiles_max_advance_positive'),
    )
    op.create_index('ix_room_profiles_id', 'room_profiles', ['id'])
    op.create_index('ix_room_profiles_name', 'room_profiles', ['name'])
    op.create_index('ix_room_profiles_code', 'room_profiles', ['code'])
    op.create_index('ix_room_profiles_schedule_id', 'room_profiles', ['schedule_id'])
    op.create_index('ix_room_profiles_status', 'room_profiles', ['status'])
    op.create_index('ix_room_profiles_status_capacity', 'room_profiles', ['status', 'capacity'])
    op.create_index('ix_room_profiles_floor_or_zone', 'room_profiles', ['floor_or_zone'])
    op.create_index('ix_room_profiles_time_created', 'room_profiles', ['time_created'])
    op.create_index('ix_room_profiles_time_updated', 'room_profiles', ['time_updated'])

    op.create_table(
        'room_bookings',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('room_id', sa.Integer(), sa.ForeignKey('room_profiles.id', ondelete='CASCADE'), nullable=False),
        sa.Column('appointment_id', sa.Integer(), sa.ForeignKey('appointments.id', ondelete='SET NULL'), nullable=True),
        sa.Column('google_event_id', sa.String(length=255), nullable=True),
        sa.Column('meet_link', sa.String(length=2048), nullable=True),
        sa.Column('requester_name', sa.String(length=120), nullable=False),
        sa.Column('requester_email', sa.String(length=255), nullable=False),
        sa.Column('organization_name', sa.String(length=200), nullable=False),
        sa.Column('purpose', sa.Text(), nullable=False),
        sa.Column('attendee_count', sa.Integer(), nullable=False),
        sa.Column('equipment_notes', sa.Text(), nullable=True),
        sa.Column('start_time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('end_time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('approval_status', sa.String(length=20), nullable=False, server_default='pending'),
        sa.Column('rejection_reason', sa.Text(), nullable=True),
        sa.Column(
            'reviewed_by_subscriber_id',
            sa.Integer(),
            sa.ForeignKey('subscribers.id', ondelete='SET NULL'),
            nullable=True,
        ),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancel_token_hash', sa.String(length=64), nullable=False),
        sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('time_created', sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column('time_updated', sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.UniqueConstraint('cancel_token_hash', name='uq_room_bookings_cancel_token_hash'),
        sa.CheckConstraint('attendee_count > 0', name='ck_room_bookings_attendee_positive'),
        sa.CheckConstraint('end_time > start_time', name='ck_room_bookings_time_range'),
    )
    op.create_index('ix_room_bookings_id', 'room_bookings', ['id'])
    op.create_index('ix_room_bookings_room_id', 'room_bookings', ['room_id'])
    op.create_index('ix_room_bookings_appointment_id', 'room_bookings', ['appointment_id'])
    op.create_index('ix_room_bookings_google_event_id', 'room_bookings', ['google_event_id'])
    op.create_index('ix_room_bookings_start_time', 'room_bookings', ['start_time'])
    op.create_index('ix_room_bookings_end_time', 'room_bookings', ['end_time'])
    op.create_index('ix_room_bookings_approval_status', 'room_bookings', ['approval_status'])
    op.create_index('ix_room_bookings_cancel_token_hash', 'room_bookings', ['cancel_token_hash'])
    op.create_index('ix_room_bookings_room_time', 'room_bookings', ['room_id', 'start_time', 'end_time'])
    op.create_index('ix_room_bookings_status_start', 'room_bookings', ['approval_status', 'start_time'])
    op.create_index('ix_room_bookings_requester_email', 'room_bookings', ['requester_email'])
    op.create_index('ix_room_bookings_time_created', 'room_bookings', ['time_created'])
    op.create_index('ix_room_bookings_time_updated', 'room_bookings', ['time_updated'])

    if dialect == 'postgresql':
        op.execute('CREATE EXTENSION IF NOT EXISTS btree_gist;')
        op.execute(
            """
            ALTER TABLE room_bookings
            ADD CONSTRAINT excl_room_bookings_no_overlap
            EXCLUDE USING gist (
                room_id WITH =,
                tstzrange(start_time, end_time, '[)') WITH &&
            )
            WHERE (approval_status IN ('auto_approved', 'approved'));
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        op.execute('ALTER TABLE room_bookings DROP CONSTRAINT IF EXISTS excl_room_bookings_no_overlap;')

    op.drop_table('room_bookings')
    op.drop_table('room_profiles')
