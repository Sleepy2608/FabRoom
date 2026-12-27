# FabRoom Backend Setup & Deployment Guide

Upstream base commit (`thunderbird/appointment`, branch `main`): `9b8db54306ae63fd7c094e958f59db4f6b3db216`

## 1. Local Development Quick Start

1. Copy the environment template:
   ```bash
   cp backend/.env.example backend/.env
   ```
2. Generate strong secrets and paste them into `backend/.env`:
   - `DB_SECRET`
   - `SESSION_SECRET`
   - `CSRF_SECRET`
   - `JWT_SECRET`
   - `SIGNED_SECRET`
   (e.g. `openssl rand -hex 32`)
3. Set admin settings in `backend/.env`:
   - `AUTH_SCHEME=password`
   - `APP_ALLOW_FIRST_TIME_REGISTER=True` (disable after creating the first admin account!)
   - `APP_ADMIN_ALLOW_LIST=admin@your-center.vn`
4. Start the backend + infrastructure stack (frontend is excluded by default via the `default-ui` profile):
   ```bash
   docker compose up --build
   ```
   Optional: to run the original upstream UI for debugging:
   ```bash
   docker compose --profile default-ui up --build
   ```
5. Run database migrations:
   ```bash
   docker compose exec backend alembic upgrade head
   ```
6. Useful local ports:
   - API: `http://localhost:5000` (OpenAPI docs: `http://localhost:5000/docs`)
   - Mailpit Web UI: `http://localhost:8026` (SMTP: `1026` external / `1025` internal container)
   - Flower (Celery monitor): `http://localhost:5556`
   - PostgreSQL 17: `localhost:5435`
   - Redis Stack: `localhost:6379` (Insights: `8070`)

## 2. Google Cloud Console Setup

1. Create or select a project in [Google Cloud Console](https://console.cloud.google.com/).
2. Enable **Google Calendar API**.
3. Configure **OAuth consent screen**:
   - **Important**: If your app stays in **Testing** mode, refresh tokens expire every **7 days**. Publish the app to **Production** (or set it to **Internal** if using Google Workspace) so refresh tokens remain valid.
4. Add the required scopes:
   - `https://www.googleapis.com/auth/calendar.readonly`
   - `https://www.googleapis.com/auth/calendar.events`
   - `https://www.googleapis.com/auth/userinfo.email`
   - `openid`
5. Create **OAuth 2.0 Client ID** (type: **Web application**):
   - Authorized redirect URI (local): `http://localhost:5000/google/callback`
   - Authorized redirect URI (prod): `https://api.your-domain.vn/google/callback`
6. Copy credentials into `backend/.env`:
   - `GOOGLE_AUTH_CLIENT_ID`
   - `GOOGLE_AUTH_SECRET`
   - `GOOGLE_AUTH_PROJECT_ID`
   - `GOOGLE_AUTH_CALLBACK`
   - `GOOGLE_INVITE_ENABLED=True`
   - `GOOGLE_MEET_ENABLED=True` (only if your Google account supports auto-generated Meet links)
7. Note on **Webhook** (`POST /webhooks/google-calendar`):
   - Google Calendar push notifications require a **public HTTPS URL** with a valid TLS certificate. In local dev, use a tunnel (e.g., Cloudflare Tunnel or ngrok) if you need live webhook delivery.

## 3. Production Cloud Deployment Checklist

Before deploying to your cloud server:
- [ ] Replace `JWT_SECRET`, `DB_SECRET`, `SESSION_SECRET`, `CSRF_SECRET`, `SIGNED_SECRET` with strong random values (`openssl rand -hex 32`).
- [ ] Change `DATABASE_PASSWORD` and set `REDIS_PASSWORD`.
- [ ] Set `APP_ENV=prod` (disables public `/openapi.json` and `/docs` unless intentionally exposed behind VPN).
- [ ] Set `APP_ALLOW_FIRST_TIME_REGISTER=False` immediately after creating the initial admin account.
- [ ] Disable `FLOWER_UNAUTHENTICATED_API` or remove public port `5556` from the firewall/compose.
- [ ] Configure real SMTP (`SMTP_URL`, `SMTP_PORT`, `SMTP_SECURITY=STARTTLS` or `SSL`, `SMTP_USER`, `SMTP_PASS`, `SERVICE_EMAIL`).
- [ ] Restrict `ALLOWED_ORIGINS` to your exact frontend HTTPS domain(s) (never `*` with `allow_credentials=True`).
- [ ] Put a reverse proxy (Caddy / Nginx / Cloudflare) in front of port `5000` with HTTPS enabled and forward `X-Forwarded-For` / `X-Forwarded-Proto`.
- [ ] Verify PostgreSQL `btree_gist` extension is installed during `alembic upgrade head` so the `excl_room_bookings_no_overlap` constraint is active.
- [ ] Run automated backups for PostgreSQL volume `apmt_db`.
- [ ] Set up `GOOGLE_CALENDAR_WEBHOOK` HTTPS domain and renew watch channels via `celery-beat`.
