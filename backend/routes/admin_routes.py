"""Protected Staff & Administrator routes.

- StaffOrAdminUser: overview, add/edit residences, upload media, view/update inquiries.
- AdminUser ONLY: delete residences, manage users & Make Staff, AI logs & AI settings.
"""
import base64
import binascii

from fastapi import APIRouter, HTTPException, Query

from ..auth import sessions
from ..auth.dependencies import AdminUser, StaffOrAdminUser
from ..database import repositories as repo
from ..database.connection import DbConn, transaction
from ..schemas.models import (
    AISettingsUpdate,
    InquiryStatusUpdate,
    MediaUploadRequest,
    PropertyCreate,
    PropertyUpdate,
    UserUpdateRequest,
)
from ..services import cache

router = APIRouter(prefix="/api/admin", tags=["admin"])

_MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB max


def _detect_image_mime(raw: bytes) -> str | None:
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


@router.get("/stats")
def get_stats(actor: StaffOrAdminUser, conn: DbConn):
    key = "admin:stats"
    cached = cache.get(key)
    if cached is None:
        cached = repo.admin_stats(conn)
        cache.set(key, cached, ttl_seconds=30.0)
    data = dict(cached)
    if actor["role"] != "admin":
        data.pop("ai_cost_usd_month", None)
    return {**data, "cached": True}


@router.post("/media", status_code=201)
def upload_media(payload: MediaUploadRequest, actor: StaffOrAdminUser, conn: DbConn):
    b64 = payload.data_base64.split(",", 1)[-1].strip()
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="Invalid base64 image payload.")

    if len(raw) == 0 or len(raw) > _MAX_IMAGE_BYTES:
        raise HTTPException(status_code=422, detail="Image must be under 3 MB.")

    mime = _detect_image_mime(raw)
    if not mime:
        raise HTTPException(status_code=422, detail="Only JPEG, PNG, and WebP images are allowed.")

    clean_b64 = base64.b64encode(raw).decode("ascii")
    with transaction(conn):
        media_id = repo.create_media(
            conn,
            filename=payload.filename[:120],
            content_type=mime,
            data_b64=clean_b64,
            size_bytes=len(raw),
            uploaded_by=actor["id"],
        )
        repo.write_audit(conn, actor["id"], "media.uploaded", "media", media_id, {"size": len(raw)})

    return {"id": media_id, "url": f"/api/media/{media_id}", "content_type": mime, "size_bytes": len(raw)}


@router.get("/properties")
def admin_list_properties(
    actor: StaffOrAdminUser,
    conn: DbConn,
    q: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_properties(conn, q=q, page=page, page_size=page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.post("/properties", status_code=201)
def admin_create_property(payload: PropertyCreate, actor: StaffOrAdminUser, conn: DbConn):
    with transaction(conn):
        prop = repo.create_property(conn, payload.model_dump())
        repo.write_audit(conn, actor["id"], "property.created", "property", prop["id"], {"title": prop["title"]})
    cache.invalidate_prefix("props:")
    cache.invalidate_prefix("admin:stats")
    return prop


def _update_prop(property_id: int, payload: PropertyUpdate, actor: dict, conn) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    if repo.get_property(conn, property_id) is None:
        raise HTTPException(status_code=404, detail="Residence not found.")
    with transaction(conn):
        updated = repo.update_property(conn, property_id, changes)
        repo.write_audit(conn, actor["id"], "property.updated", "property", property_id, {"fields": list(changes.keys())})
    cache.invalidate_prefix("props:")
    cache.invalidate_prefix("admin:stats")
    return updated


@router.put("/properties/{property_id}")
def admin_put_property(property_id: int, payload: PropertyUpdate, actor: StaffOrAdminUser, conn: DbConn):
    return _update_prop(property_id, payload, actor, conn)


@router.patch("/properties/{property_id}")
def admin_patch_property(property_id: int, payload: PropertyUpdate, actor: StaffOrAdminUser, conn: DbConn):
    return _update_prop(property_id, payload, actor, conn)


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
    actor: StaffOrAdminUser,
    conn: DbConn,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = repo.list_inquiries(conn, status, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.patch("/inquiries/{inquiry_id}")
def admin_update_inquiry(inquiry_id: int, payload: InquiryStatusUpdate, actor: StaffOrAdminUser, conn: DbConn):
    if repo.get_inquiry(conn, inquiry_id) is None:
        raise HTTPException(status_code=404, detail="Inquiry not found.")
    with transaction(conn):
        updated = repo.update_inquiry_status(conn, inquiry_id, payload.status)
        repo.write_audit(conn, actor["id"], "inquiry.status_updated", "inquiry", inquiry_id, {"status": payload.status})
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
def admin_update_user(user_id: int, payload: UserUpdateRequest, admin: AdminUser, conn: DbConn):
    target = repo.get_user(conn, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="You cannot modify your own active admin account.")

    if payload.role is not None:
        if target["role"] == "admin":
            raise HTTPException(status_code=403, detail="Administrator role cannot be changed via API.")

    with transaction(conn):
        if payload.is_active is not None:
            repo.set_user_active(conn, user_id, payload.is_active)
            if not payload.is_active:
                sessions.revoke_all_user_sessions(conn, user_id)
            repo.write_audit(conn, admin["id"], "user.status_updated", "user", user_id, {"is_active": payload.is_active})

        if payload.role is not None:
            repo.set_user_role(conn, user_id, payload.role)
            if payload.role == "user":
                sessions.revoke_all_user_sessions(conn, user_id)
            repo.write_audit(conn, admin["id"], "user.role_updated", "user", user_id, {"role": payload.role})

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
