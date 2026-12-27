# FabRoom API Reference

Base URL (local dev): `http://localhost:5000`
Interactive OpenAPI docs (when `APP_ENV=dev`): `http://localhost:5000/docs`

## 1. Authentication & Authorization

- **Admin / Operations Staff**: Authenticate using `AUTH_SCHEME=password` (Argon2 + JWT HS256).
  1. Call `POST /token` with `application/x-www-form-urlencoded` body: `username=<admin_email>&password=<password>`.
  2. Receive `{"access_token": "<jwt>", "token_type": "bearer"}`.
  3. Send `Authorization: Bearer <jwt>` on all `/admin/*` endpoints.
  4. The user's email must be listed in `APP_ADMIN_ALLOW_LIST`.
- **Important**: Google OAuth (`/google/auth`, `/google/callback`) is only used to connect the center's Google Calendar account. It does **not** replace admin JWT authentication.
- **Public Users (Guests / Startups)**: Do not need to log in. Booking cancellation is verified by `{ "email", "cancel_token" }`. The plain `cancel_token` is returned once when creating a booking and sent in the confirmation email; only its SHA-256 hash is stored in PostgreSQL.

## 2. Standard Error Format

FastAPI returns standard JSON errors:

```json
{
  "detail": "Selected time slot conflicts with an existing booking (including buffer time)."
}
```

Common HTTP status codes:
- `401`: Missing or invalid Bearer JWT.
- `403`: Admin email not in `APP_ADMIN_ALLOW_LIST`, or invalid `email` + `cancel_token`.
- `404`: Room, calendar, schedule, or booking not found.
- `409`: Room in `maintenance`, double-booking conflict, Google Calendar busy conflict, or invalid state transition.
- `422`: Validation error (`attendee_count > capacity`, duration out of bounds, past time, `max_advance_days` exceeded, invalid timezone).
- `502`: Google Calendar API synchronization failed.

## 3. Public Endpoints (No JWT Required)

### `GET /rooms`
List and filter meeting rooms.
Query params:
- `capacity_min` (int, optional)
- `amenity` (str, optional, case-insensitive)
- `status` (`active` | `maintenance`, optional)
- `floor_or_zone` (str, optional, substring match)
- `start_time`, `end_time` (ISO-8601 UTC, optional): when both are provided, returns only active rooms free during that interval.

### `GET /rooms/{room_id}`
Returns public room metadata (never exposes calendar credentials or internal IDs).

### `GET /rooms/{room_id}/availability`
Query params:
- `date` (`YYYY-MM-DD`, optional)
- `start_time`, `end_time` (ISO-8601, optional override)
- `timezone` (default: `Asia/Ho_Chi_Minh`)

Returns sanitized free/busy intervals only:
```json
{
  "room_id": 1,
  "room_code": "FL-A1",
  "room_name": "FabLab Alpha",
  "timezone": "Asia/Ho_Chi_Minh",
  "range_start": "2026-12-28T00:00:00+07:00",
  "range_end": "2026-12-29T00:00:00+07:00",
  "slots": [
    {"start": "2026-12-28T00:00:00+07:00", "end": "2026-12-28T09:00:00+07:00", "status": "free"},
    {"start": "2026-12-28T09:00:00+07:00", "end": "2026-12-28T10:10:00+07:00", "status": "busy"}
  ]
}
```
Internal Google Calendar event metadata (`summary`/`title`, `description`, `attendees`, `organizer`) is never returned.

### `POST /bookings`
Create a booking or pending approval request.

Request:
```json
{
  "room_id": 1,
  "requester_name": "Nguyen Van A",
  "requester_email": "a@startup.vn",
  "organization_name": "Alpha Robotics",
  "purpose": "Investor pitch rehearsal",
  "attendee_count": 6,
  "equipment_notes": "HDMI adapter",
  "start_time": "2026-12-29T02:00:00Z",
  "end_time": "2026-12-29T03:00:00Z",
  "create_meet_link": true
}
```

Response (`201 Created`):
```json
{
  "booking_id": 12,
  "room_id": 1,
  "room_name": "FabLab Alpha",
  "approval_status": "auto_approved",
  "start_time": "2026-12-29T02:00:00Z",
  "end_time": "2026-12-29T03:00:00Z",
  "meet_link": "https://meet.google.com/abc-defg-hij",
  "google_event_id": "evt_123",
  "cancel_token": "plain-token-shown-once",
  "message": "Booking confirmed and synced to Google Calendar."
}
```

### `POST /bookings/cancel`
Cancel a booking using `email` + `cancel_token` (optional `booking_id`).

Request:
```json
{
  "email": "a@startup.vn",
  "cancel_token": "plain-token-shown-once"
}
```

## 4. Admin Endpoints (Bearer JWT Required)

- `GET /admin/rooms`: List all room profiles including `calendar_id` and `schedule_id`.
- `POST /admin/rooms`: Create a room profile linked to a Google Calendar (`calendar_id` unique).
- `PUT /admin/rooms/{room_id}`: Update room configuration.
- `PATCH /admin/rooms/{room_id}/status`: Quick toggle `{"status": "active" | "maintenance"}`.
- `DELETE /admin/rooms/{room_id}`: Delete a room profile.
- `GET /admin/bookings`: Filter by `room_id`, `approval_status`, `start_time`, `end_time`, `requester_email`.
- `POST /admin/bookings/{booking_id}/approve?create_meet_link=false`: Re-check conflicts (DB + Google FreeBusy), insert Google Calendar event, mark `approved`, send email.
- `POST /admin/bookings/{booking_id}/reject`: Body `{"reason": "..."}`. Marks `rejected`, sends email.
- `POST /admin/bookings/{booking_id}/cancel`: Admin cancellation, deletes Google event if synced, sends email.
- `GET /admin/calendar/overview?start_time=...&end_time=...&timezone=Asia/Ho_Chi_Minh`: Aggregated room schedule view.
- `GET /admin/google/status`: Google OAuth connection status, available calendars, linked rooms, and push watch channel status.

## 5. Google Calendar Integration Endpoints (Upstream)

- `GET /google/auth`: Initiate Google OAuth flow (requires admin/subscriber JWT + session).
- `GET /google/callback`: OAuth callback from Google.
- `POST /google/disconnect`: Disconnect Google account.
- `POST /webhooks/google-calendar`: Push notification webhook receiver (requires public HTTPS in production).
