"""Ocozan FastAPI application entry point."""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from .auth.security import hash_password, is_valid_email, normalize_email, password_policy_errors
from .config import get_settings, startup_warnings
from .database import repositories as repo
from .database.connection import connect, transaction
from .database.schema import init_db
from .routes import admin_routes, auth_routes, public_routes

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("ocozan")


def _bootstrap_admin_from_env(conn) -> None:
    """Create initial admin solely from Render/server environment variables (never hardcoded)."""
    email = normalize_email(os.getenv("ADMIN_EMAIL", ""))
    password = os.getenv("ADMIN_PASSWORD", "")
    full_name = os.getenv("ADMIN_NAME", "Ocozan Admin").strip() or "Ocozan Admin"
    if not email or not password:
        return
    if not is_valid_email(email) or password_policy_errors(password):
        logger.warning("ADMIN_EMAIL or ADMIN_PASSWORD failed validation; admin bootstrap skipped.")
        return

    existing = repo.get_user_auth_row(conn, email)
    if existing is None:
        pw_hash, pw_salt = hash_password(password)
        with transaction(conn):
            user = repo.create_user(conn, full_name, email, pw_hash, pw_salt, role="admin")
            repo.write_audit(conn, user["id"], "admin.bootstrapped_from_env", "user", user["id"])
        logger.info("Bootstrapped admin account for %s", email)
    elif existing["role"] != "admin":
        logger.warning("ADMIN_EMAIL already belongs to a non-admin account; skipping auto-promotion.")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    conn = connect()
    try:
        init_db(conn)
        repo.purge_old_sessions(conn)
        _bootstrap_admin_from_env(conn)
    finally:
        conn.close()

    for note in startup_warnings(settings):
        logger.warning(note)
    logger.info("Ocozan API ready (env=%s, db=%s)", settings.app_env, settings.database_path)
    yield


settings = get_settings()
app = FastAPI(
    title="Ocozan API",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_and_limits(request: Request, call_next):
    raw_len = request.headers.get("content-length")
    if raw_len:
        try:
            if int(raw_len) > settings.max_body_bytes:
                return JSONResponse(status_code=413, content={"detail": "Request payload too large."})
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header."})

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.exception_handler(Exception)
async def safe_exception_handler(_request: Request, exc: Exception):
    logger.exception("Unhandled server error: %s", type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "An internal server error occurred."})


app.include_router(auth_routes.router)
app.include_router(public_routes.router)
app.include_router(admin_routes.router)


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/home.html", methods=["GET", "HEAD"], include_in_schema=False)
def serve_home():
    if not settings.home_html.exists():
        return JSONResponse(status_code=404, content={"detail": "home.html not found."})
    return FileResponse(settings.home_html)


@app.api_route("/admin.html", methods=["GET", "HEAD"], include_in_schema=False)
def serve_admin():
    if not settings.admin_html.exists():
        return JSONResponse(status_code=404, content={"detail": "admin.html not found."})
    return FileResponse(settings.admin_html)