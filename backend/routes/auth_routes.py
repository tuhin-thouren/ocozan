"""Authentication routes: signup, login, logout, current session."""
import sqlite3

from fastapi import APIRouter, HTTPException, Request, Response

from ..auth import sessions
from ..auth.dependencies import CurrentUser, extract_token
from ..auth.security import dummy_verify, hash_password, password_policy_errors, verify_password
from ..config import get_settings
from ..database import repositories as repo
from ..database.connection import DbConn, transaction
from ..schemas.models import LoginRequest, SignupRequest
from ..services import cache
from ..services.rate_limiter import check_rate_limit, get_client_ip

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/signup", status_code=201)
def signup(payload: SignupRequest, request: Request, response: Response, conn: DbConn):
    settings = get_settings()
    check_rate_limit("signup", get_client_ip(request), settings.rate_signup_per_min)

    if payload.confirm_password is not None and payload.password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="Passwords do not match.")

    policy_errors = password_policy_errors(payload.password)
    if policy_errors:
        raise HTTPException(
            status_code=422,
            detail="Password must contain " + ", ".join(policy_errors) + ".",
        )

    pw_hash, pw_salt = hash_password(payload.password)
    try:
        with transaction(conn):
            # SECURITY: always force role='user' server-side
            user = repo.create_user(conn, payload.full_name, payload.email, pw_hash, pw_salt, role="user")
            token = sessions.create_session(conn, user["id"])
            repo.write_audit(conn, user["id"], "auth.signup", "user", user["id"])
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    cache.invalidate_prefix("admin:stats")
    sessions.set_session_cookie(response, token)
    return {"access_token": token, "token_type": "bearer", "user": user}


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response, conn: DbConn):
    settings = get_settings()
    check_rate_limit("login", get_client_ip(request), settings.rate_login_per_min)

    row = repo.get_user_auth_row(conn, payload.email)
    if row is None:
        dummy_verify(payload.password)
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    if not verify_password(payload.password, row["password_hash"], row["password_salt"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    if not row["is_active"]:
        raise HTTPException(status_code=403, detail="This account has been suspended.")

    with transaction(conn):
        token = sessions.create_session(conn, row["id"])
        repo.write_audit(conn, row["id"], "auth.login", "user", row["id"])

    user = repo.get_user(conn, row["id"])
    sessions.set_session_cookie(response, token)
    return {"access_token": token, "token_type": "bearer", "user": user}


@router.post("/logout")
def logout(request: Request, response: Response, conn: DbConn):
    raw_token = extract_token(request)
    with transaction(conn):
        sessions.revoke_session(conn, raw_token)
    sessions.clear_session_cookie(response)
    return {"ok": True}


@router.get("/me")
def me(user: CurrentUser):
    return user
