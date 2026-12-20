"""Grounded AI Concierge service.

Strictly honest: if AI_API_KEY is not set in `.env`, returns HTTP 503 instead of fake replies.
"""
import re
import sqlite3
import time

import httpx
from fastapi import HTTPException

from ..config import get_settings
from ..database import repositories as repo

_STOP_WORDS = {
    "the", "and", "for", "with", "show", "tell", "about", "what", "how",
    "can", "you", "are", "is", "in", "of", "to", "a", "an", "me", "i",
    "please", "need", "want", "find", "looking", "have", "any",
}


def _extract_hints(text: str) -> tuple[int | None, str | None, float | None, list[str]]:
    low = text.lower()
    beds = None
    m_bed = re.search(r"(\d+)\s*(?:bed|br|bhk|bedroom)", low)
    if m_bed:
        beds = int(m_bed.group(1))

    ptype = None
    for candidate in ("penthouse", "apartment", "villa", "duplex", "studio", "loft"):
        if candidate in low:
            ptype = candidate
            break

    max_price = None
    m_price = re.search(r"(?:under|below|max)\s*\$?\s*([\d,]+(?:\.\d+)?)\s*(k|m)?", low)
    if m_price:
        val = float(m_price.group(1).replace(",", ""))
        unit = (m_price.group(2) or "").lower()
        if unit == "k":
            val *= 1_000
        elif unit == "m":
            val *= 1_000_000
        max_price = val

    tokens = [
        tok for tok in re.findall(r"[a-z0-9]+", low)
        if len(tok) >= 3 and tok not in _STOP_WORDS
    ][:6]
    return beds, ptype, max_price, tokens


def _format_inventory(items: list[dict]) -> str:
    if not items:
        return "No matching available residences were found in the Ocozan database right now."
    lines = []
    for p in items:
        lines.append(
            f"- [ID {p['id']}] {p['title']} | {p['city']} ({p['neighborhood']}) | "
            f"{p['property_type']} | {p['currency']} {p['price']:,.0f} | "
            f"{p['bedrooms']} bed / {p['bathrooms']} bath / {p['area_sqft']:,.0f} sqft | "
            f"status: {p['status']}"
        )
    return "\n".join(lines)


async def handle_chat(
    conn: sqlite3.Connection,
    *,
    message: str,
    session_id: str,
    user_id: int | None,
) -> dict:
    settings = get_settings()
    ai_cfg = repo.get_ai_settings(conn)

    if not settings.ai_configured:
        repo.insert_ai_conversation(
            conn,
            session_id=session_id,
            user_id=user_id,
            user_message=message,
            ai_reply=None,
            property_ids=[],
            latency_ms=0,
            cost_usd=0.0,
            status_code=503,
        )
        raise HTTPException(
            status_code=503,
            detail="AI Concierge is not connected yet. Add AI_API_KEY to .env when you are ready.",
        )

    monthly_spend = repo.month_ai_spend(conn)
    budget_cap = ai_cfg["monthly_budget_usd"]
    if budget_cap > 0 and monthly_spend >= budget_cap:
        repo.insert_ai_conversation(
            conn,
            session_id=session_id,
            user_id=user_id,
            user_message=message,
            ai_reply=None,
            property_ids=[],
            latency_ms=0,
            cost_usd=0.0,
            status_code=429,
        )
        raise HTTPException(
            status_code=429,
            detail="Monthly AI budget limit reached. Please contact our team directly.",
        )

    beds, ptype, max_price, tokens = _extract_hints(message)
    matches = repo.ai_candidates(
        conn, bedrooms=beds, property_type=ptype, max_price=max_price, tokens=tokens, limit=6
    )
    if not matches and (beds or ptype or max_price or tokens):
        matches = repo.ai_candidates(conn, bedrooms=None, property_type=None, max_price=None, tokens=[], limit=4)

    inventory_text = _format_inventory(matches)
    history = repo.recent_turns(conn, session_id, limit=3)
    system_prompt = f"{ai_cfg['system_prompt']}\n\nCurrent Ocozan Database Inventory:\n{inventory_text}"

    start = time.perf_counter()
    reply_text = ""
    in_tokens = 0
    out_tokens = 0

    try:
        async with httpx.AsyncClient(timeout=settings.ai_timeout_seconds) as client:
            if settings.ai_provider == "openai":
                messages = [{"role": "system", "content": system_prompt}]
                for u_msg, a_msg in history:
                    messages.append({"role": "user", "content": u_msg})
                    messages.append({"role": "assistant", "content": a_msg})
                messages.append({"role": "user", "content": message})

                resp = await client.post(
                    f"{settings.ai_base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                    json={"model": settings.ai_model, "messages": messages, "temperature": 0.2},
                )
                resp.raise_for_status()
                payload = resp.json()
                reply_text = payload["choices"][0]["message"]["content"].strip()
                usage = payload.get("usage") or {}
                in_tokens = int(usage.get("prompt_tokens", 0))
                out_tokens = int(usage.get("completion_tokens", 0))

            elif settings.ai_provider == "gemini":
                contents = []
                for u_msg, a_msg in history:
                    contents.append({"role": "user", "parts": [{"text": u_msg}]})
                    contents.append({"role": "model", "parts": [{"text": a_msg}]})
                contents.append({"role": "user", "parts": [{"text": message}]})

                url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.ai_model}:generateContent"
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": settings.ai_api_key},
                    json={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": contents,
                        "generationConfig": {"temperature": 0.2},
                    },
                )
                resp.raise_for_status()
                payload = resp.json()
                reply_text = payload["candidates"][0]["content"]["parts"][0]["text"].strip()
                usage = payload.get("usageMetadata") or {}
                in_tokens = int(usage.get("promptTokenCount", 0))
                out_tokens = int(usage.get("candidatesTokenCount", 0))
    except httpx.HTTPError:
        elapsed = int((time.perf_counter() - start) * 1000)
        repo.insert_ai_conversation(
            conn,
            session_id=session_id,
            user_id=user_id,
            user_message=message,
            ai_reply=None,
            property_ids=[],
            latency_ms=elapsed,
            cost_usd=0.0,
            status_code=503,
        )
        raise HTTPException(status_code=503, detail="AI provider temporarily unavailable.")

    elapsed_ms = int((time.perf_counter() - start) * 1000)
    cost_usd = round(
        (in_tokens / 1_000_000) * settings.ai_price_in_per_m
        + (out_tokens / 1_000_000) * settings.ai_price_out_per_m,
        6,
    )
    prop_ids = [p["id"] for p in matches]

    repo.insert_ai_conversation(
        conn,
        session_id=session_id,
        user_id=user_id,
        user_message=message,
        ai_reply=reply_text,
        property_ids=prop_ids,
        latency_ms=elapsed_ms,
        cost_usd=cost_usd,
        status_code=200,
    )

    return {
        "reply": reply_text,
        "recommended_properties": matches,
        "sources": [f"Property #{p['id']}: {p['title']}" for p in matches],
        "latency_ms": elapsed_ms,
        "estimated_cost_usd": cost_usd,
        "session_id": session_id,
    }
