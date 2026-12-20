"""FastAPI dependencies enforcing strict RBAC (user vs staff vs admin)."""
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from ..database.connection import DbConn
from . import sessions


def extract_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return request.cookies.get(sessions.COOKIE_NAME)


def get_optional_user(request: Request, conn: DbConn) -> dict | None:
    return sessions.resolve_session(conn, extract_token(request))


def get_current_user(user: Annotated[dict | None, Depends(get_optional_user)]) -> dict:
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.", headers={"WWW-Authenticate": "Bearer"})
    return user


def require_staff_or_admin(user: Annotated[dict, Depends(get_current_user)]) -> dict:
    if user["role"] not in {"admin", "staff"}:
        raise HTTPException(status_code=403, detail="Staff or administrator access required.")
    return user


def require_admin(user: Annotated[dict, Depends(get_current_user)]) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required.")
    return user


OptionalUser = Annotated[dict | None, Depends(get_optional_user)]
CurrentUser = Annotated[dict, Depends(get_current_user)]
StaffOrAdminUser = Annotated[dict, Depends(require_staff_or_admin)]
AdminUser = Annotated[dict, Depends(require_admin)]
