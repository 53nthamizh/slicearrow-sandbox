# slicearrow-sandbox

Throwaway Flask app for SPEC-005: SIRPI/SliceArrow deploy-pipeline due-diligence.

**Scope:** minimal but real. One module, three templates, Postgres-backed login
and a small write/read loop. No MMM logic, no client data, no real secrets.
The whole point is to exercise a real container deploy end-to-end on a
disposable identity before trusting the platform with anything real.

## Endpoints

| Route         | Auth | Behavior                                                                 |
|---------------|------|--------------------------------------------------------------------------|
| `GET /`       | —    | Status page (env-injected version + probe badges for db/s3/metrics)      |
| `GET /healthz`| —    | `{"status":"ok","db":<bool>}` — 200 even if Postgres is down             |
| `GET /version`| —    | `{"version":..., "commit":..., "built_at":...}`                          |
| `GET /metrics`| —    | Prometheus text; renders "not configured" body if disabled               |
| `GET /probe/s3` | —  | Object-store probe; graceful "not configured" until v2 wires boto3       |
| `GET /login`  | —    | Login form. Returns 503 + "not configured" if `DATABASE_URL` is unset    |
| `POST /login` | —    | Email + password against local `users` table; 302 on success, 401 on bad |
| `GET /logout` | —    | Clears the session                                                       |
| `GET /notes`  | yes  | Authenticated write/read against the `notes` table (max 50, newest first)|
| `POST /notes` | yes  | Insert a note (max 2000 chars)                                           |

All version values come from env (`APP_VERSION`, `GIT_COMMIT`, `BUILT_AT`) with
safe fallbacks so the app never crashes on missing env. Admin user is seeded
from `ADMIN_EMAIL`/`ADMIN_PASSWORD` at startup.

## Environment

| Var                  | Default                   | Notes                                      |
|----------------------|---------------------------|--------------------------------------------|
| `PORT`               | `8080`                    | gunicorn bind port inside the container    |
| `APP_VERSION`        | `0.0.0-dev`               | shown on `/` and `/version`                |
| `GIT_COMMIT`         | `unknown`                 | shown on `/` and `/version`                |
| `BUILT_AT`           | `unset`                   | shown on `/` and `/version`                |
| `DATABASE_URL`       | *(unset)*                 | pg DSN; missing → app degrades gracefully  |
| `ADMIN_EMAIL`        | *(unset)*                 | seeded into `users` on startup             |
| `ADMIN_PASSWORD`     | *(unset)*                 | required alongside `ADMIN_EMAIL` to seed   |
| `FLASK_SECRET_KEY`   | ephemeral random          | stable key required across restarts        |
| `S3_ENDPOINT`/`S3_BUCKET` | *(unset)*             | object-store probe stays "not configured"  |
| `ENABLE_PROMETHEUS`  | *(unset)*                 | `/metrics` returns real text only when set |

## Local run (no Docker)

```bash
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Without Postgres (graceful — login/notes will show "not configured"):
python app.py

# With Postgres on 127.0.0.1:5432:
createdb sandbox
DATABASE_URL=postgresql://USER:PASS@127.0.0.1:5432/sandbox \
  ADMIN_EMAIL=admin@example.test ADMIN_PASSWORD=changeme \
  FLASK_SECRET_KEY=dev-secret \
  python app.py
```

Then:

- http://127.0.0.1:8080/        — status page
- http://127.0.0.1:8080/healthz — `{"status":"ok","db":true}`
- http://127.0.0.1:8080/version — env-injected build info
- http://127.0.0.1:8080/login   — sign in
- http://127.0.0.1:8080/notes   — write/read

## Docker (single container, no Postgres)

```bash
docker build -t slicearrow-sandbox:dev .
docker run --rm -p 8080:8080 \
  -e APP_VERSION=0.2.0 \
  -e GIT_COMMIT=$(git rev-parse --short HEAD 2>/dev/null || echo local) \
  -e BUILT_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ) \
  -e ADMIN_EMAIL=admin@example.test \
  -e ADMIN_PASSWORD=changeme \
  -e FLASK_SECRET_KEY=replace-me \
  slicearrow-sandbox:dev
```

The container runs as a non-root user (`uid 10001`), exposes 8080, and respects
`$PORT`.

## Docker Compose (with bundled Postgres)

```bash
docker compose up --build
```

This starts `app` (port 8080) and `db` (Postgres 17 alpine, persistent volume).
The app waits for the db healthcheck before starting, then creates the schema
and seeds the admin user from `ADMIN_EMAIL` / `ADMIN_PASSWORD` in the compose
file. The bundled `ADMIN_PASSWORD` is `sandbox-admin-pw` — change it before
sharing the image.

## Layout

```
.
├── app.py                   # single Flask module
├── templates/
│   ├── status.html          # status page (with probe badges)
│   ├── login.html           # login form
│   └── notes.html           # authenticated write/read
├── probes/                  # graceful-degradation seams for v2
│   ├── __init__.py
│   ├── db_probe.py          # db introspection (calls into app lazily)
│   ├── s3_probe.py          # S3 stub (returns not-configured)
│   └── metrics_probe.py     # prometheus stub
├── requirements.txt         # Flask 3.1.3, gunicorn 23.0.0, Werkzeug 3.1.8, psycopg 3.2.3
├── Dockerfile               # python:3.13-slim, non-root, gunicorn
├── docker-compose.yml       # app + postgres 17-alpine
├── .dockerignore
├── .gitignore
└── README.md
```

## Acceptance check (compose)

```bash
docker compose up --build -d
sleep 5

curl -fsS http://127.0.0.1:8080/healthz
# {"db":true,"status":"ok"}

curl -fsS http://127.0.0.1:8080/version
# {"built_at":"local","commit":"local-dev","version":"0.2.0-local"}

# login + write a note + read it back
curl -fsS -c cookies.txt -b cookies.txt \
  -d '[email protected]&password=sandbox-admin-pw' \
  http://127.0.0.1:8080/login       # 302
curl -fsS -c cookies.txt -b cookies.txt \
  -d 'body=hello slicearrow' \
  http://127.0.0.1:8080/notes        # 302
curl -fsS -c cookies.txt -b cookies.txt \
  http://127.0.0.1:8080/notes | grep 'hello slicearrow'
```

## SliceArrow deploy (to fill in once known)

The deploy-flow steps Anand sends for SIRPI/SliceArrow will go here as a
short, copy-pasteable block (build command, registry push command, env
injection notes). Until that lands, this section is intentionally blank.

## License

Internal/throwaway. No license granted.
