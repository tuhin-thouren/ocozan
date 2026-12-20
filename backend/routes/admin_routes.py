"""Protected administrator routes. Every endpoint enforces `AdminUser` (401/403)."""
from fastapi import APIRouter, HTTPException, Query

from ..auth import sessions
from ..auth.dependencies import AdminUser
from ..database import repositories as repo
from ..database.connection import DbConn, transaction
from ..schemas.models import (
    AISettingsUpdate,
    InquiryStatusUpdate,
    PropertyCreate,
    PropertyUpdate,
    UserStatusUpdate,
)
from ..services import cache

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/stats")
def get_stats(admin: AdminUser, conn: DbConn):
    cached = cache.get("admin:stats")
    if cached is not None:
        return {**cached, "cached": True}
    stats = repo.admin_stats(conn)
    cache.set("admin:stats", stats, ttl_seconds=30.0)
    return {**stats, "cached": False}


@router.get("/properties")
def admin_list_properties(
    admin: AdminUser,
    conn: DbConn,
    q: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_properties(conn, q=q, page=page, page_size=page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/properties", status_code=201)
def admin_create_property(payload: PropertyCreate, admin: AdminUser, conn: DbConn):
    with transaction(conn):
        prop = repo.create_property(conn, payload.model_dump())
        repo.write_audit(conn, admin["id"], "property.created", "property", prop["id"], {"title": prop["title"]})
    cache.invalidate_prefix("props:")
    cache.invalidate_prefix("admin:stats")
    return prop


def _update_prop(property_id: int, payload: PropertyUpdate, admin: dict, conn) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    if repo.get_property(conn, property_id) is None:
        raise HTTPException(status_code=404, detail="Residence not found.")
    with transaction(conn):
        updated = repo.update_property(conn, property_id, changes)
        repo.write_audit(conn, admin["id"], "property.updated", "property", property_id, {"fields": list(changes.keys())})
    cache.invalidate_prefix("props:")
    cache.invalidate_prefix("admin:stats")
    return updated


@router.put("/properties/{property_id}")
def admin_put_property(property_id: int, payload: PropertyUpdate, admin: AdminUser, conn: DbConn):
    return _update_prop(property_id, payload, admin, conn)


@router.patch("/properties/{property_id}")
def admin_patch_property(property_id: int, payload: PropertyUpdate, admin: AdminUser, conn: DbConn):
    return _update_prop(property_id, payload, admin, conn)


@router.delete("/properties/{property_id}")
def admin_delete_property(property_id: int, admin: AdminUser, conn: DbConn):
    with transaction(conn):
        deleted = repo.delete_property(conn, property_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Residence not found.")
        repo.write_audit(conn, admin["id"], "property.deleted", "property", property_id)
    cache.invalidate_prefix("props:")
    cache.invalidate_prefix("admin:stats")
    return {"ok": True, "id": property_id}


@router.get("/inquiries")
def admin_list_inquiries(
    admin: AdminUser,
    conn: DbConn,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_inquiries(conn, status, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.patch("/inquiries/{inquiry_id}")
def admin_update_inquiry(inquiry_id: int, payload: InquiryStatusUpdate, admin: AdminUser, conn: DbConn):
    if repo.get_inquiry(conn, inquiry_id) is None:
        raise HTTPException(status_code=404, detail="Inquiry not found.")
    with transaction(conn):
        updated = repo.update_inquiry_status(conn, inquiry_id, payload.status)
        repo.write_audit(conn, admin["id"], "inquiry.status_updated", "inquiry", inquiry_id, {"status": payload.status})
    cache.invalidate_prefix("admin:stats")
    return updated


@router.get("/users")
def admin_list_users(
    admin: AdminUser,
    conn: DbConn,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_users(conn, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.patch("/users/{user_id}")
def admin_update_user(user_id: int, payload: UserStatusUpdate, admin: AdminUser, conn: DbConn):
    target = repo.get_user(conn, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    if user_id == admin["id"] and not payload.is_active:
        raise HTTPException(status_code=400, detail="You cannot suspend your own active admin account.")

    with transaction(conn):
        repo.set_user_active(conn, user_id, payload.is_active)
        if not payload.is_active:
            sessions.revoke_all_user_sessions(conn, user_id)
        repo.write_audit(conn, admin["id"], "user.status_updated", "user", user_id, {"is_active": payload.is_active})
    cache.invalidate_prefix("admin:stats")
    return repo.get_user(conn, user_id)


@router.get("/ai-logs")
def admin_ai_logs(
    admin: AdminUser,
    conn: DbConn,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_ai_logs(conn, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/ai-settings")
def admin_get_ai_settings(admin: AdminUser, conn: DbConn):
    return repo.get_ai_settings(conn)


@router.patch("/ai-settings")
def admin_update_ai_settings(payload: AISettingsUpdate, admin: AdminUser, conn: DbConn):
    changes = payload.model_dump(exclude_unset=True)
    with transaction(conn):
        updated = repo.update_ai_settings(conn, changes)
        repo.write_audit(conn, admin["id"], "ai.settings_updated", "ai_settings", 1, {"fields": list(changes.keys())})
    return updated
