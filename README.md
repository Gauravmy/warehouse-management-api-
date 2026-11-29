# warehouse-management-api-

REST API for the **Warehouse Management System**: a 5 × 5 automated shuttle warehouse
(columns A–E, rows 1–5) where **A1 is the transfer point** and the other **24 locations store one pallet each**.
Built with **Python 3.11, Django 5.1 and Django REST Framework**.

- Frontend (React + TypeScript): https://github.com/Gauravmy/Warehouse-Management-System
- This repository (API): https://github.com/Gauravmy/warehouse-management-api-
- Architecture, data model and design decisions: see `DESIGN.md` in the frontend repository.

## Requirements

| Item | Version |
|---|---|
| Python | **3.11** (tested with 3.11.9; Django 5.1 supports 3.10–3.13) |
| Database | SQLite (default, local/evaluation) or PostgreSQL via `DATABASE_URL` (production; tested with PostgreSQL 19) |

## Quick start (SQLite)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# demo account credentials (choose your own values)
export EVAL_ADMIN_USERNAME=admin        EVAL_ADMIN_PASSWORD='<admin password>'
export EVAL_AUDITOR_USERNAME=auditor    EVAL_AUDITOR_PASSWORD='<auditor password>'
export EVAL_TECHNICIAN_USERNAME=technician EVAL_TECHNICIAN_PASSWORD='<technician password>'

python manage.py migrate --noinput
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
```

PowerShell uses `$env:EVAL_ADMIN_PASSWORD = '...'` instead of `export`. Alternatively copy `.env.example`
to `.env` – it is loaded automatically and never overrides variables already set in the environment.

Check it is up: `GET http://127.0.0.1:8000/api/health/` → `{"status": "ok", "database": "ok", ...}`.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `SQLITE_PATH` | `./db.sqlite3` | SQLite file location (parent folders are created). Ignored when `DATABASE_URL` is set. |
| `DATABASE_URL` | – | e.g. `postgres://user:pass@host:5432/db`. When set, PostgreSQL is used instead of SQLite. |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated host names. |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173,…:4173` | Comma-separated frontend origins allowed to call the API. |
| `DJANGO_SECRET_KEY` | dev-only key | **Must** be set in production. |
| `DJANGO_DEBUG` | `false` | Debug mode. |
| `DJANGO_SECURE` | `false` | `true` behind HTTPS: secure cookies + proxy SSL header. |
| `EVAL_ADMIN_USERNAME` / `EVAL_ADMIN_PASSWORD` | `admin` / – | Admin demo account (password required by `seed_demo`). |
| `EVAL_AUDITOR_USERNAME` / `EVAL_AUDITOR_PASSWORD` | `auditor` / – | Auditor demo account. |
| `EVAL_TECHNICIAN_USERNAME` / `EVAL_TECHNICIAN_PASSWORD` | `technician` / – | Technician demo account. |

## Database, migrations and seeding

```bash
python manage.py migrate --noinput   # creates schema, the 25 grid cells (A1 = transfer point) and SHUTTLE-01
python manage.py seed_demo           # idempotent demo data
```

`seed_demo` can be run any number of times. It:

- **creates or updates** the three demo accounts from the `EVAL_*` variables (sets role, re-activates them and sets
  the password to the variable's value); it fails with a clear error if a password variable is missing;
- makes sure all 25 locations and the shuttle exist (existing shuttle values are left untouched);
- adds six sample pallets (`SEED-0001` … `SEED-0006`) **only if** that pallet number never existed and its location
  is free – a sample pallet that was later unloaded is never recreated;
- adds reproducible **synthetic** occupancy history for the six days before today, only for days without a snapshot
  (real snapshots are never overwritten). The value for a date is derived from the date itself, so it is identical on
  every machine and every run.

It never deletes anything and never touches unrelated users or pallets. The three passwords must each be
**12–128 characters without whitespace** and must differ from each other, otherwise the command stops with an error.
Use `python manage.py seed_demo --skip-users` to refresh only the data.

## Tests

```bash
python manage.py test
```

35 tests (`accounts/tests.py`, `warehouse/tests.py`) cover: grid layout, load/unload, every validation rule,
duplicate and occupied-location rejection, role permissions on every protected endpoint, user management,
token revocation, seed idempotency, the 7-day history logic and a **two-thread race** for the same location
(exactly one request wins with 201, the other gets 409).
Latest local run: **35 passed on SQLite** (an earlier 33-test version also passed on PostgreSQL 19).

## API overview

All endpoints are under `/api/`. Authenticate with `Authorization: Token <token>` from the login endpoint.
Errors always look like `{"error": {"code", "message", "fields"}, "detail"}`.

| Method & path | Roles | Description |
|---|---|---|
| `GET /health/` | public | Liveness + database check |
| `POST /auth/login/` | public | `{username, password}` → `{token, user}` |
| `POST /auth/logout/` | any | Revokes the token |
| `GET /auth/me/` | any | Current user incl. `role` and `permissions` |
| `GET /warehouse/` | any | 25 locations with state (`FREE`/`OCCUPIED`/`TRANSFER`), pallet info and summary |
| `GET /locations/<code>/` | any | One location |
| `POST /pallets/load/` | admin, technician | `{pallet_number, barcode, product_name, quantity, location}` → 201 |
| `POST /locations/<code>/unload/` | admin, technician | Optional `{pallet_number}` guard → 200 |
| `GET /pallets/?status=STORED\|UNLOADED\|ALL` | any | Pallet list |
| `GET /pallets/<id>/` | any | Pallet with movement history |
| `GET /movements/?limit=n` | any | Latest stock movements |
| `GET /dashboard/` | any | Summary, recent movements and shuttle |
| `GET /auditor/dashboard/` | admin, auditor | Summary, stored pallets, 7-day history and its definition |
| `GET /shuttles/`, `GET /shuttles/<id>/` | any | Shuttle identifier, status, battery (read-only) |
| `PATCH /shuttles/<id>/` | admin | Update `status`, `battery_percent` |
| `GET/POST /users/` | admin | List / create users |
| `GET/PATCH/DELETE /users/<id>/` | admin | Read / change role, names, active flag / deactivate |
| `POST /users/<id>/set-password/` | admin | Set or reset a password (revokes that user's tokens) |

Status codes: `400` validation, `401` not signed in, `403` role not allowed, `404` unknown id, `409` business
conflict (`duplicate_pallet`, `location_occupied`, `location_empty`, `pallet_mismatch`, `concurrent_conflict`).

### Validation rules (load)

| Field | Rule |
|---|---|
| `pallet_number` | 1–32 chars, letters/digits/`.`/`_`/`-`, starts with letter or digit; unique (case-insensitive) among pallets in stock |
| `barcode` | 6–32 chars, letters/digits/`-`, no spaces |
| `product_name` | required, ≤ 120 chars, not blank |
| `quantity` | whole number 1–100 000 (decimals, strings like `"2.5"` and booleans rejected) |
| `location` | `A`–`E` + `1`–`5`, not `A1`, must be free |

## Production deployment (Render, free plan)

Live API: **https://gauravmy-wms-api.onrender.com** (health: `/api/health/`), backed by Render PostgreSQL
`gauravmy-wms-db`. Frontend: https://gauravmy-wms-ui.onrender.com. The free instance sleeps after 15 minutes idle,
so the first request can take about a minute.

`render.yaml` is a Render Blueprint that creates the free PostgreSQL database, this API (gunicorn) and the static
frontend. On each start the service runs `migrate` and `seed_demo`, then gunicorn. Demo passwords are entered in the
Render dashboard (`sync: false`) and are never stored in the repository.

## Project layout

```
config/            settings (env-driven), urls, wsgi
accounts/          custom User model with role, auth + user-management endpoints
warehouse/         models, services (transactions), serializers, views, permissions, errors
warehouse/management/commands/seed_demo.py
```
