"""Public API routes: health, properties, media serving, inquiries, AI Concierge."""
import base64

from fastapi import APIRouter, HTTPException, Query, Request, Response

from ..auth.dependencies import OptionalUser
from ..config import get_settings
from ..database import repositories as repo
from ..database.connection import DbConn, transaction
from ..schemas.models import AIChatRequest, InquiryCreate
from ..services import ai_service, cache
from ..services.rate_limiter import check_rate_limit, get_client_ip

router = APIRouter(prefix="/api", tags=["public"])


@router.get("/health")
def health(conn: DbConn):
    conn.execute("SELECT 1").fetchone()
    settings = get_settings()
    return {
        "status": "ok",
        "database": "postgresql" if settings.uses_postgres else "sqlite",
        "ai_configured": settings.ai_configured,
    }


@router.get("/media/{media_id}")
def serve_media(media_id: int, conn: DbConn):
    media = repo.get_media(conn, media_id)
    if not media:
        raise HTTPException(status_code=404, detail="Image not found.")
    raw = base64.b64decode(media["data_b64"])
    return Response(
        content=raw,
        media_type=media["content_type"],
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/properties")
def get_properties(
    conn: DbConn,
    city: str | None = None,
    bedrooms: int | None = Query(default=None, ge=0),
    max_price: float | None = Query(default=None, gt=0),
    property_type: str | None = None,
    q: str | None = None,
    sort: str = "newest",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    cache_key = f"props:{city}:{bedrooms}:{max_price}:{property_type}:{q}:{sort}:{page}:{page_size}"
    cached = cache.get(cache_key)
    if cached is not None:
        return {**cached, "cached": True}

    items, total = repo.list_properties(
        conn,
        city=city,
        bedrooms=bedrooms,
        max_price=max_price,
        property_type=property_type,
        q=q,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    payload = {"items": items, "total": total, "page": page, "page_size": page_size}
    cache.set(cache_key, payload, ttl_seconds=30.0)
    return {**payload, "cached": False}


@router.get("/properties/{property_id}")
def get_property_detail(property_id: int, conn: DbConn):
    prop = repo.get_property(conn, property_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Residence not found.")
    return prop


@router.post("/inquiries", status_code=201)
def submit_inquiry(payload: InquiryCreate, request: Request, conn: DbConn, user: OptionalUser):
    settings = get_settings()
    check_rate_limit("inquiry", get_client_ip(request), settings.rate_inquiry_per_min)

    if payload.property_id is not None and repo.get_property(conn, payload.property_id) is None:
        raise HTTPException(status_code=404, detail="Referenced residence not found.")

    with transaction(conn):
        inq = repo.create_inquiry(
            conn,
            full_name=payload.full_name,
            email=payload.email,
            phone=payload.phone,
            inquiry_type=payload.inquiry_type,
            message=payload.message,
            property_id=payload.property_id,
            user_id=user["id"] if user else None,
        )
        repo.write_audit(conn, user["id"] if user else None, "inquiry.created", "inquiry", inq["id"])

    cache.invalidate_prefix("admin:stats")
    return inq


@router.post("/ai/chat")
async def ai_chat(payload: AIChatRequest, request: Request, conn: DbConn, user: OptionalUser):
    ai_cfg = repo.get_ai_settings(conn)
    try:
        check_rate_limit("ai_chat", get_client_ip(request), ai_cfg["rate_limit_per_minute"])
    except HTTPException:
        with transaction(conn):
            repo.insert_ai_conversation(
                conn,
                session_id=payload.session_id,
                user_id=user["id"] if user else None,
                user_message=payload.message,
                ai_reply=None,
                property_ids=[],
                latency_ms=0,
                cost_usd=0.0,
                status_code=429,
            )
        raise

    return await ai_service.handle_chat(
        conn,
        message=payload.message,
        session_id=payload.session_id,
        user_id=user["id"] if user else None,
    )
