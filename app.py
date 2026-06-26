"""SliceArrow sandbox app (throwaway deploy test, SPEC-005).

Single-module Flask app. Exercises:
  - status page (env-injected version + db state)
  - /healthz probe
  - /version JSON
  - /login (email + password against local Postgres user table)
  - /notes (authenticated write/read against Postgres)

Degrades gracefully: missing DATABASE_URL keeps the app running and renders
"not configured" notices; /healthz still returns 200.

No MMM logic, no client data, no real secrets.
"""

from __future__ import annotations

import os
import secrets
import socket
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from typing import Iterator

import psycopg
from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from probes import db_probe, metrics_probe, s3_probe

APP_NAME = "slicearrow-sandbox"

DEFAULT_VERSION = "0.0.0-dev"
DEFAULT_COMMIT = "unknown"
DEFAULT_BUILT_AT = "unset"

SESSION_USER_KEY = "uid"
SECRET_KEY_ENV = "FLASK_SECRET_KEY"


# ---------- env helpers ----------


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _db_dsn() -> str | None:
    dsn = os.environ.get("DATABASE_URL")
    if dsn is None or dsn.strip() == "":
        return None
    return dsn


# ---------- db helpers ----------


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id           SERIAL PRIMARY KEY,
    email        TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS notes (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body       TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def db_status() -> dict:
    """Return db state for status page. Never raises."""
    dsn = _db_dsn()
    if dsn is None:
        return {"configured": False, "reachable": False, "detail": "DATABASE_URL not set"}
    try:
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        return {"configured": True, "reachable": True, "detail": "ok"}
    except Exception as exc:
        return {"configured": True, "reachable": False, "detail": f"{type(exc).__name__}: {exc}"}


@contextmanager
def db_conn() -> Iterator[psycopg.Connection]:
    dsn = _db_dsn()
    if dsn is None:
        raise RuntimeError("DATABASE_URL not configured")
    conn = psycopg.connect(dsn)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db_and_seed() -> None:
    """Create schema and seed admin user from env. Silent if no DB configured."""
    dsn = _db_dsn()
    if dsn is None:
        return
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
        admin_email = os.environ.get("ADMIN_EMAIL")
        admin_password = os.environ.get("ADMIN_PASSWORD")
        if admin_email and admin_password:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO users (email, password_hash) VALUES (%s, %s) "
                "ON CONFLICT (email) DO NOTHING",
                (admin_email.strip().lower(), generate_password_hash(admin_password)),
            )
        conn.commit()


# ---------- auth helpers ----------


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if SESSION_USER_KEY not in session:
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def current_user() -> dict | None:
    uid = session.get(SESSION_USER_KEY)
    if uid is None:
        return None
    dsn = _db_dsn()
    if dsn is None:
        return None
    try:
        with psycopg.connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, email FROM users WHERE id = %s", (uid,))
                row = cur.fetchone()
        if row is None:
            return None
        return {"id": row[0], "email": row[1]}
    except Exception:
        return None


# ---------- view helpers ----------


def base_context() -> dict:
    return {
        "app_name": APP_NAME,
        "version": _env("APP_VERSION", DEFAULT_VERSION),
        "commit": _env("GIT_COMMIT", DEFAULT_COMMIT),
        "built_at": _env("BUILT_AT", DEFAULT_BUILT_AT),
        "server_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "hostname": socket.gethostname(),
        "db": db_status(),
        "s3": s3_probe.status(),
        "metrics": metrics_probe.status(),
    }


# ---------- factory ----------


def build_app() -> Flask:
    app = Flask(__name__)

    secret = os.environ.get(SECRET_KEY_ENV)
    if not secret:
        secret = secrets.token_hex(32)
        app.logger.warning(
            "FLASK_SECRET_KEY not set; generated ephemeral key. "
            "Sessions will not survive restarts. Set FLASK_SECRET_KEY in prod."
        )
    app.config["SECRET_KEY"] = secret
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    init_db_and_seed()

    @app.get("/")
    def index():
        return render_template("status.html", **base_context())

    @app.get("/healthz")
    def healthz():
        # Never 500: the whole point of this probe is to tell the LB the
        # process is alive even if downstream deps are misbehaving.
        return {"status": "ok", "db": db_status()["reachable"]}, 200

    @app.get("/version")
    def version():
        return {
            "version": _env("APP_VERSION", DEFAULT_VERSION),
            "commit": _env("GIT_COMMIT", DEFAULT_COMMIT),
            "built_at": _env("BUILT_AT", DEFAULT_BUILT_AT),
        }, 200

    @app.get("/metrics")
    def metrics():
        # Optional Prometheus text endpoint. Returns "not configured" body if
        # the client library is missing or env is unset. Still 200 so the
        # scraper doesn't flag the pod.
        return metrics_probe.render(), 200, {"Content-Type": "text/plain; version=0.0.4"}

    @app.route("/login", methods=["GET", "POST"])
    def login():
        dsn = _db_dsn()
        if dsn is None:
            return render_template(
                "login.html",
                not_configured=True,
                detail="DATABASE_URL not set",
                app_name=APP_NAME,
            ), 503

        if request.method == "POST":
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            if not email or not password:
                flash("Email and password are required.", "error")
                return render_template("login.html", not_configured=False, app_name=APP_NAME), 400
            try:
                with psycopg.connect(dsn) as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT id, password_hash FROM users WHERE email = %s",
                            (email,),
                        )
                        row = cur.fetchone()
            except Exception as exc:
                return render_template(
                    "login.html",
                    not_configured=True,
                    detail=f"db error: {type(exc).__name__}: {exc}",
                    app_name=APP_NAME,
                ), 503

            if row is None or not check_password_hash(row[1], password):
                flash("Invalid email or password.", "error")
                return render_template("login.html", not_configured=False, app_name=APP_NAME), 401

            session.clear()
            session[SESSION_USER_KEY] = row[0]
            return redirect(request.args.get("next") or url_for("notes"))

        return render_template("login.html", not_configured=False, app_name=APP_NAME)

    @app.get("/logout")
    def logout():
        session.clear()
        return redirect(url_for("index"))

    @app.route("/notes", methods=["GET", "POST"])
    @login_required
    def notes():
        dsn = _db_dsn()
        if dsn is None:
            return render_template(
                "notes.html",
                not_configured=True,
                detail="DATABASE_URL not set",
                user=current_user(),
                notes_list=[],
                app_name=APP_NAME,
            )

        user = current_user()
        if user is None:
            session.clear()
            return redirect(url_for("login"))

        if request.method == "POST":
            body = (request.form.get("body") or "").strip()
            if body:
                with db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO notes (user_id, body) VALUES (%s, %s)",
                            (user["id"], body[:2000]),
                        )

        with db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, body, created_at FROM notes "
                    "WHERE user_id = %s ORDER BY id DESC LIMIT 50",
                    (user["id"],),
                )
                rows = cur.fetchall()

        notes_list = [
            {"id": r[0], "body": r[1], "created_at": r[2].astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")}
            for r in rows
        ]
        return render_template(
            "notes.html",
            not_configured=False,
            user=user,
            notes_list=notes_list,
            app_name=APP_NAME,
        )

    @app.get("/probe/s3")
    def probe_s3():
        return s3_probe.run_check(), 200

    return app


app = build_app()


if __name__ == "__main__":
    port = _env_int("PORT", 8080)
    app.run(host="0.0.0.0", port=port, debug=False)
