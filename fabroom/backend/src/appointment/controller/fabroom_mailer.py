"""Email notification helpers for FabRoom booking lifecycle events."""

import datetime
import html
import logging
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from appointment.controller.mailer import Mailer
from appointment.database.fabroom_models import RoomBooking, RoomProfile

logger = logging.getLogger(__name__)


def _resolve_tz(tz_name: str | None = None) -> ZoneInfo:
    target = tz_name or os.getenv('DEFAULT_DISPLAY_TIMEZONE', 'Asia/Ho_Chi_Minh')
    try:
        return ZoneInfo(target)
    except ZoneInfoNotFoundError:
        return ZoneInfo('UTC')


def _format_window(start_time: datetime.datetime, end_time: datetime.datetime, tz_name: str | None = None) -> str:
    tz = _resolve_tz(tz_name)
    start_utc = start_time if start_time.tzinfo else start_time.replace(tzinfo=datetime.UTC)
    end_utc = end_time if end_time.tzinfo else end_time.replace(tzinfo=datetime.UTC)
    s_local = start_utc.astimezone(tz)
    e_local = end_utc.astimezone(tz)
    return f'{s_local.strftime("%d/%m/%Y %H:%M")} - {e_local.strftime("%H:%M")} ({tz.key})'


def _send_fabroom_mail(to: str, subject: str, plain: str, html_body: str) -> None:
    sender = os.getenv('SERVICE_EMAIL') or 'no-reply@fabroom.local'
    try:
        mailer = Mailer(to=to, sender=sender, subject=subject, plain=plain, html=html_body, attachments=[])
        mailer.send()
    except Exception:
        logger.exception('[fabroom_mailer] Failed to send email to %s with subject=%s', to, subject)


def _render_html(
    heading: str,
    intro: str,
    room: RoomProfile,
    booking: RoomBooking,
    window: str,
    meet_link: str | None = None,
    cancel_token: str | None = None,
    reason: str | None = None,
) -> str:
    rows = [
        f'<li><strong>Phòng:</strong> {html.escape(room.name)} ({html.escape(room.code)})</li>',
        f'<li><strong>Thời gian:</strong> {html.escape(window)}</li>',
        f'<li><strong>Đơn vị:</strong> {html.escape(booking.organization_name)}</li>',
        f'<li><strong>Số người tham dự:</strong> {booking.attendee_count}</li>',
        f'<li><strong>Mục đích:</strong> {html.escape(booking.purpose)}</li>',
    ]
    if meet_link:
        safe_link = html.escape(meet_link, quote=True)
        rows.append(f'<li><strong>Google Meet:</strong> <a href="{safe_link}">{safe_link}</a></li>')
    if reason:
        rows.append(f'<li><strong>Lý do:</strong> {html.escape(reason)}</li>')

    cancel_block = ''
    if cancel_token:
        frontend_url = (os.getenv('FRONTEND_URL') or 'http://localhost:3000').rstrip('/')
        cancel_url = f'{frontend_url}/bookings/cancel'
        cancel_block = (
            f'<p>Để hủy lịch, truy cập <a href="{html.escape(cancel_url, quote=True)}">{html.escape(cancel_url)}</a> '
            f'với email <code>{html.escape(booking.requester_email)}</code> và mã hủy lịch: '
            f'<code>{html.escape(cancel_token)}</code></p>'
        )

    return (
        '<html><body style="font-family: sans-serif; color: #1f2937; line-height: 1.5;">'
        f'<h2>{html.escape(heading)}</h2>'
        f'<p>{html.escape(intro)}</p>'
        f'<ul>{"".join(rows)}</ul>'
        f'{cancel_block}'
        '<p style="color:#6b7280; font-size: 12px;">FabRoom - Trung tâm Đổi mới Sáng tạo</p>'
        '</body></html>'
    )


def send_booking_email(
    event: str,
    booking: RoomBooking,
    room: RoomProfile,
    *,
    cancel_token: str | None = None,
    reason: str | None = None,
) -> None:
    """Send lifecycle email for: pending, auto_approved, approved, rejected, cancelled."""
    window = _format_window(booking.start_time, booking.end_time)

    templates = {
        'pending': (
            f'[FabRoom] Đã tiếp nhận yêu cầu đặt phòng {room.code}',
            'Yêu cầu đặt phòng đang chờ duyệt',
            'Chúng tôi đã tiếp nhận yêu cầu đặt phòng của bạn. Bộ phận vận hành sẽ xem xét và phản hồi sớm.',
        ),
        'auto_approved': (
            f'[FabRoom] Xác nhận đặt phòng {room.code}',
            'Đặt phòng thành công',
            'Lượt đặt phòng của bạn đã được tự động xác nhận và đồng bộ lên lịch trung tâm.',
        ),
        'approved': (
            f'[FabRoom] Yêu cầu đặt phòng {room.code} đã được duyệt',
            'Yêu cầu đặt phòng đã được duyệt',
            'Bộ phận vận hành đã duyệt yêu cầu của bạn và đồng bộ lên lịch trung tâm.',
        ),
        'rejected': (
            f'[FabRoom] Yêu cầu đặt phòng {room.code} bị từ chối',
            'Yêu cầu đặt phòng chưa được chấp nhận',
            'Rất tiếc, yêu cầu đặt phòng của bạn đã bị từ chối.',
        ),
        'cancelled': (
            f'[FabRoom] Đã hủy lịch đặt phòng {room.code}',
            'Xác nhận hủy đặt phòng',
            'Lượt đặt phòng của bạn đã được hủy.',
        ),
    }

    subject, heading, intro = templates[event]
    plain_lines = [
        heading,
        intro,
        f'Phòng: {room.name} ({room.code})',
        f'Thời gian: {window}',
        f'Đơn vị: {booking.organization_name}',
        f'Số người: {booking.attendee_count}',
        f'Mục đích: {booking.purpose}',
    ]
    if booking.meet_link and event in ('auto_approved', 'approved'):
        plain_lines.append(f'Google Meet: {booking.meet_link}')
    if reason and event == 'rejected':
        plain_lines.append(f'Lý do: {reason}')
    if cancel_token and event in ('pending', 'auto_approved', 'approved'):
        plain_lines.append(f'Email hủy lịch: {booking.requester_email}')
        plain_lines.append(f'Mã hủy lịch (cancel_token): {cancel_token}')

    html_body = _render_html(
        heading=heading,
        intro=intro,
        room=room,
        booking=booking,
        window=window,
        meet_link=booking.meet_link if event in ('auto_approved', 'approved') else None,
        cancel_token=cancel_token if event in ('pending', 'auto_approved', 'approved') else None,
        reason=reason if event == 'rejected' else None,
    )
    _send_fabroom_mail(booking.requester_email, subject, '\n'.join(plain_lines), html_body)
