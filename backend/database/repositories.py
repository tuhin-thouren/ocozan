"""Data access layer: parameterized queries compatible with both SQLite and PostgreSQL."""
import json
import re
from datetime import timedelta

from ..config import get_settings
from .connection import now_iso, to_iso, utcnow

_FORBIDDEN_AUDIT_KEYS = ("password", "hash", "salt", "token", "secret", "api_key", "authorization")


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def page_window(page: int, page_size: int, max_size: int = 200) -> tuple[int, int, int]:
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), max_size))
    return page, page_size, (page - 1) * page_size


def _loads_list(text: str | None) -> list:
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def month_start_iso() -> str:
    return to_iso(utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0))


def reference_id(inquiry_id: int) -> str:
    return f"OCZ-{inquiry_id:06d}"


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "residence"


# ---------------------------------------------------------------- users
def _user(row) -> dict:
    return {
        "id": row["id"],
        "name": row["full_name"],
        "email": row["email"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
    }


_USER_COLUMNS = "id, full_name, email, role, is_active, created_at"


def get_user_auth_row(conn, email: str):
    return conn.execute(
        "SELECT id, full_name, email, role, is_active, created_at, password_hash, password_salt "
        "FROM users WHERE email = ?",
        (email,),
    ).fetchone()


def get_user(conn, user_id: int) -> dict | None:
    row = conn.execute("SELECT " + _USER_COLUMNS + " FROM users WHERE id = ?", (user_id,)).fetchone()
    return _user(row) if row else None


def create_user(conn, full_name: str, email: str, password_hash: str, password_salt: str, role: str = "user") -> dict:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO users (full_name, email, password_hash, password_salt, role, is_active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        (full_name, email, password_hash, password_salt, role, ts, ts),
    )
    return get_user(conn, cur.lastrowid)


def list_users(conn, page: int, page_size: int) -> tuple[list[dict], int]:
    page, page_size, offset = page_window(page, page_size)
    total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    rows = conn.execute(
        "SELECT " + _USER_COLUMNS + " FROM users ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        (page_size, offset),
    ).fetchall()
    return [_user(r) for r in rows], total


def set_user_active(conn, user_id: int, active: bool) -> None:
    conn.execute("UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?", (1 if active else 0, now_iso(), user_id))


def set_user_role(conn, user_id: int, role: str) -> None:
    conn.execute("UPDATE users SET role = ?, updated_at = ? WHERE id = ?", (role, now_iso(), user_id))


# ---------------------------------------------------------------- sessions
def insert_session(conn, user_id: int, token_hash: str, expires_at: str) -> None:
    conn.execute(
        "INSERT INTO sessions (user_id, token_hash, expires_at, created_at) VALUES (?, ?, ?, ?)",
        (user_id, token_hash, expires_at, now_iso()),
    )


def find_user_by_token_hash(conn, token_hash: str) -> dict | None:
    row = conn.execute(
        "SELECT u.id, u.full_name, u.email, u.role, u.is_active, u.created_at "
        "FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ? AND s.revoked_at IS NULL AND s.expires_at > ? AND u.is_active = 1",
        (token_hash, now_iso()),
    ).fetchone()
    return _user(row) if row else None


def revoke_session(conn, token_hash: str) -> None:
    conn.execute(
        "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL", (now_iso(), token_hash)
    )


def revoke_user_sessions(conn, user_id: int) -> int:
    cur = conn.execute(
        "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now_iso(), user_id)
    )
    return cur.rowcount


def purge_old_sessions(conn) -> None:
    cutoff = to_iso(utcnow() - timedelta(days=1))
    conn.execute("DELETE FROM sessions WHERE expires_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)", (cutoff, cutoff))


# ---------------------------------------------------------------- media uploads
def create_media(conn, *, filename: str, content_type: str, data_b64: str, size_bytes: int, uploaded_by: int | None) -> int:
    cur = conn.execute(
        "INSERT INTO uploaded_media (filename, content_type, data_b64, size_bytes, uploaded_by, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (filename, content_type, data_b64, size_bytes, uploaded_by, now_iso()),
    )
    return cur.lastrowid


def get_media(conn, media_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, filename, content_type, data_b64, size_bytes, created_at FROM uploaded_media WHERE id = ?",
        (media_id,),
    ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "filename": row["filename"],
        "content_type": row["content_type"],
        "data_b64": row["data_b64"],
        "size_bytes": row["size_bytes"],
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------- properties
_PROPERTY_COLUMNS = {
    "title": "title",
    "neighborhood": "neighborhood",
    "city": "city",
    "property_type": "property_type",
    "price": "price",
    "bedrooms": "bedrooms",
    "bathrooms": "bathrooms",
    "area_sqft": "sqft",
    "status": "status",
    "description": "description",
}
_SORTS = {
    "newest": " ORDER BY created_at DESC, id DESC",
    "price_asc": " ORDER BY price ASC, id ASC",
    "price_desc": " ORDER BY price DESC, id DESC",
}


def _property(row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "slug": row["slug"],
        "city": row["city"],
        "neighborhood": row["neighborhood"] or "",
        "property_type": row["property_type"],
        "price": float(row["price"]),
        "currency": get_settings().currency,
        "bedrooms": int(row["bedrooms"]),
        "bathrooms": float(row["bathrooms"]),
        "area_sqft": float(row["sqft"]),
        "status": row["status"],
        "description": row["description"] or "",
        "amenities": _loads_list(row["amenities_json"]),
        "images": _loads_list(row["images_json"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _bedroom_clause(bedrooms: int) -> str:
    return "bedrooms >= ?" if bedrooms >= 4 else "bedrooms = ?"


def list_properties(
    conn,
    *,
    city: str | None = None,
    bedrooms: int | None = None,
    max_price: float | None = None,
    property_type: str | None = None,
    q: str | None = None,
    sort: str = "newest",
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict], int]:
    clauses: list[str] = []
    params: list = []
    if city:
        like = "%" + escape_like(city) + "%"
        clauses.append("(city LIKE ? ESCAPE '\\' OR neighborhood LIKE ? ESCAPE '\\')")
        params += [like, like]
    if q:
        like = "%" + escape_like(q) + "%"
        clauses.append("(title LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\' OR neighborhood LIKE ? ESCAPE '\\')")
        params += [like, like, like]
    if bedrooms is not None:
        clauses.append(_bedroom_clause(bedrooms))
        params.append(bedrooms)
    if max_price is not None:
        clauses.append("price <= ?")
        params.append(max_price)
    if property_type:
        clauses.append("property_type = ?")
        params.append(property_type.lower())
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    page, page_size, offset = page_window(page, page_size)
    total = conn.execute("SELECT COUNT(*) FROM properties" + where, params).fetchone()[0]
    rows = conn.execute(
        "SELECT * FROM properties" + where + _SORTS.get(sort, _SORTS["newest"]) + " LIMIT ? OFFSET ?",
        [*params, page_size, offset],
    ).fetchall()
    return [_property(r) for r in rows], total


def get_property(conn, property_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM properties WHERE id = ?", (property_id,)).fetchone()
    return _property(row) if row else None


def unique_slug(conn, title: str, exclude_id: int | None = None) -> str:
    base = slugify(title)
    candidate, n = base, 2
    while True:
        row = conn.execute("SELECT id FROM properties WHERE slug = ?", (candidate,)).fetchone()
        if row is None or (exclude_id is not None and row["id"] == exclude_id):
            return candidate
        candidate = f"{base}-{n}"
        n += 1


def create_property(conn, data: dict) -> dict:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO properties (title, slug, city, neighborhood, property_type, price, bedrooms, bathrooms, sqft, "
        "status, description, amenities_json, images_json, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            data["title"], unique_slug(conn, data["title"]), data["city"], data.get("neighborhood", ""),
            data.get("property_type", "apartment"), data["price"], data["bedrooms"], data["bathrooms"],
            data["area_sqft"], data.get("status", "available"), data.get("description", ""),
            json.dumps(data.get("amenities", [])), json.dumps(data.get("images", [])), ts, ts,
        ),
    )
    return get_property(conn, cur.lastrowid)


def update_property(conn, property_id: int, changes: dict) -> dict | None:
    sets: list[str] = []
    params: list = []
    for key, value in changes.items():
        if key in _PROPERTY_COLUMNS:
            sets.append(_PROPERTY_COLUMNS[key] + " = ?")
            params.append(value)
        elif key == "images":
            sets.append("images_json = ?")
            params.append(json.dumps(value))
        elif key == "amenities":
            sets.append("amenities_json = ?")
            params.append(json.dumps(value))
    if sets:
        sets.append("updated_at = ?")
        params += [now_iso(), property_id]
        conn.execute("UPDATE properties SET " + ", ".join(sets) + " WHERE id = ?", params)
    return get_property(conn, property_id)


def delete_property(conn, property_id: int) -> bool:
    return conn.execute("DELETE FROM properties WHERE id = ?", (property_id,)).rowcount > 0


def ai_candidates(
    conn, *, bedrooms: int | None, property_type: str | None, max_price: float | None, tokens: list[str], limit: int = 6
) -> list[dict]:
    clauses = ["status != 'sold'"]
    params: list = []
    if bedrooms is not None:
        clauses.append(_bedroom_clause(bedrooms))
        params.append(bedrooms)
    if property_type:
        clauses.append("property_type = ?")
        params.append(property_type)
    if max_price is not None:
        clauses.append("price <= ?")
        params.append(max_price)
    if tokens:
        groups = []
        for token in tokens[:6]:
            like = "%" + escape_like(token) + "%"
            groups.append(
                "(title LIKE ? ESCAPE '\\' OR city LIKE ? ESCAPE '\\' OR neighborhood LIKE ? ESCAPE '\\' "
                "OR description LIKE ? ESCAPE '\\')"
            )
            params += [like, like, like, like]
        clauses.append("(" + " OR ".join(groups) + ")")
    rows = conn.execute(
        "SELECT * FROM properties WHERE " + " AND ".join(clauses) + " ORDER BY created_at DESC, id DESC LIMIT ?",
        [*params, limit],
    ).fetchall()
    return [_property(r) for r in rows]


# ---------------------------------------------------------------- inquiries
def _inquiry(row) -> dict:
    return {
        "id": row["id"],
        "reference_id": reference_id(row["id"]),
        "name": row["full_name"],
        "email": row["email"],
        "phone": row["phone"],
        "inquiry_type": row["inquiry_type"],
        "message": row["message"],
        "status": row["status"],
        "property_id": row["property_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_inquiry(conn, *, full_name, email, phone, inquiry_type, message, property_id, user_id) -> dict:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO inquiries (property_id, user_id, full_name, email, phone, inquiry_type, message, status, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)",
        (property_id, user_id, full_name, email, phone, inquiry_type, message, ts, ts),
    )
    return get_inquiry(conn, cur.lastrowid)


def get_inquiry(conn, inquiry_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM inquiries WHERE id = ?", (inquiry_id,)).fetchone()
    return _inquiry(row) if row else None


def list_inquiries(conn, status: str | None, page: int, page_size: int) -> tuple[list[dict], int]:
    page, page_size, offset = page_window(page, page_size)
    where, params = ("", [])
    if status:
        where, params = " WHERE status = ?", [status]
    total = conn.execute("SELECT COUNT(*) FROM inquiries" + where, params).fetchone()[0]
    rows = conn.execute(
        "SELECT * FROM inquiries" + where + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        [*params, page_size, offset],
    ).fetchall()
    return [_inquiry(r) for r in rows], total


def update_inquiry_status(conn, inquiry_id: int, status: str) -> dict | None:
    conn.execute("UPDATE inquiries SET status = ?, updated_at = ? WHERE id = ?", (status, now_iso(), inquiry_id))
    return get_inquiry(conn, inquiry_id)


# ---------------------------------------------------------------- AI
def get_ai_settings(conn) -> dict:
    row = conn.execute(
        "SELECT system_prompt, monthly_budget_cap_usd, rate_limit_per_min, updated_at FROM ai_settings WHERE id = 1"
    ).fetchone()
    return {
        "system_prompt": row["system_prompt"],
        "monthly_budget_usd": float(row["monthly_budget_cap_usd"]),
        "rate_limit_per_minute": int(row["rate_limit_per_min"]),
        "updated_at": row["updated_at"],
    }


_AI_SETTING_COLUMNS = {
    "system_prompt": "system_prompt",
    "monthly_budget_usd": "monthly_budget_cap_usd",
    "rate_limit_per_minute": "rate_limit_per_min",
}


def update_ai_settings(conn, changes: dict) -> dict:
    sets, params = [], []
    for key, value in changes.items():
        if key in _AI_SETTING_COLUMNS:
            sets.append(_AI_SETTING_COLUMNS[key] + " = ?")
            params.append(value)
    if sets:
        sets.append("updated_at = ?")
        params.append(now_iso())
        conn.execute("UPDATE ai_settings SET " + ", ".join(sets) + " WHERE id = 1", params)
    return get_ai_settings(conn)


def insert_ai_conversation(
    conn, *, session_id, user_id, user_message, ai_reply, property_ids, latency_ms, cost_usd, status_code
) -> None:
    conn.execute(
        "INSERT INTO ai_conversations (session_id, user_id, user_message, ai_reply, referenced_property_ids_json, "
        "latency_ms, estimated_cost_usd, status_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, user_id, user_message, ai_reply, json.dumps(property_ids), latency_ms, cost_usd, status_code, now_iso()),
    )


def recent_turns(conn, session_id: str, limit: int = 3) -> list[tuple[str, str]]:
    rows = conn.execute(
        "SELECT user_message, ai_reply FROM ai_conversations "
        "WHERE session_id = ? AND status_code = 200 AND ai_reply IS NOT NULL ORDER BY id DESC LIMIT ?",
        (session_id, limit),
    ).fetchall()
    return [(r["user_message"], r["ai_reply"]) for r in reversed(rows)]


def month_ai_spend(conn) -> float:
    return float(
        conn.execute(
            "SELECT COALESCE(SUM(estimated_cost_usd), 0) FROM ai_conversations WHERE created_at >= ?", (month_start_iso(),)
        ).fetchone()[0]
    )


_AI_STATUS = {200: "ok", 429: "rate limited", 503: "unavailable"}


def list_ai_logs(conn, page: int, page_size: int) -> tuple[list[dict], int]:
    page, page_size, offset = page_window(page, page_size)
    total = conn.execute("SELECT COUNT(*) FROM ai_conversations").fetchone()[0]
    rows = conn.execute(
        "SELECT id, session_id, user_message, latency_ms, estimated_cost_usd, status_code, created_at "
        "FROM ai_conversations ORDER BY id DESC LIMIT ? OFFSET ?",
        (page_size, offset),
    ).fetchall()
    items = [
        {
            "id": r["id"],
            "created_at": r["created_at"],
            "query": r["user_message"],
            "latency_ms": int(r["latency_ms"]),
            "cost_usd": float(r["estimated_cost_usd"]),
            "status_code": int(r["status_code"]),
            "status": _AI_STATUS.get(r["status_code"], "error"),
        }
        for r in rows
    ]
    return items, total


# ---------------------------------------------------------------- stats + audit
def admin_stats(conn) -> dict:
    scalar = lambda sql, params=(): conn.execute(sql, params).fetchone()[0]  # noqa: E731
    start = month_start_iso()
    avg_latency = scalar(
        "SELECT AVG(latency_ms) FROM ai_conversations WHERE created_at >= ? AND status_code = 200", (start,)
    )
    recent = conn.execute(
        "SELECT full_name, email, inquiry_type, status, created_at FROM inquiries ORDER BY created_at DESC, id DESC LIMIT 5"
    ).fetchall()
    return {
        "total_properties": int(scalar("SELECT COUNT(*) FROM properties")),
        "new_inquiries": int(scalar("SELECT COUNT(*) FROM inquiries WHERE status = 'new'")),
        "registered_users": int(scalar("SELECT COUNT(*) FROM users")),
        "ai_conversations": int(scalar("SELECT COUNT(*) FROM ai_conversations")),
        "ai_avg_latency_ms": round(float(avg_latency)) if avg_latency is not None else None,
        "ai_cost_usd_month": round(
            float(scalar("SELECT COALESCE(SUM(estimated_cost_usd), 0) FROM ai_conversations WHERE created_at >= ?", (start,))),
            6,
        ),
        "recent_inquiries": [
            {
                "name": r["full_name"], "email": r["email"], "inquiry_type": r["inquiry_type"],
                "status": r["status"], "created_at": r["created_at"],
            }
            for r in recent
        ],
    }


def write_audit(conn, actor_id: int | None, action: str, target_type: str | None = None,
                target_id=None, metadata: dict | None = None) -> None:
    safe = {k: v for k, v in (metadata or {}).items() if not any(f in k.lower() for f in _FORBIDDEN_AUDIT_KEYS)}
    conn.execute(
        "INSERT INTO audit_logs (actor_user_id, action, target_type, target_id, metadata_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (actor_id, action, target_type, None if target_id is None else str(target_id), json.dumps(safe)[:2000], now_iso()),
    )
