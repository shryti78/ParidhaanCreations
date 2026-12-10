"""
Admin AI Insights — Phase 1

Provides Gemini-powered business brief + smart action cards + festival
intelligence for the Admin Dashboard's Insights tab.

Endpoint:
    GET /api/admin/insights/ai-summary?force=false

Register in server.py (pattern matches other routers):
    from routers import admin_insights
    admin_insights.init_router(db, require_admin)
    app.include_router(admin_insights_router, prefix="/api")
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, date as date_cls
from typing import Any, Optional, List

from fastapi import APIRouter, Header, Cookie, Depends, HTTPException
from pydantic import BaseModel, Field

try:
    from llm_compat import LlmChat, UserMessage
    _HAS_LLM = True
except Exception:
    _HAS_LLM = False

# Optional: reuse existing panchang service (compute_panchang(date, location))
try:
    from panchang_service import compute_panchang
    _HAS_PANCHANG = True
except Exception:
    _HAS_PANCHANG = False


router = APIRouter(prefix="/admin/insights", tags=["Admin Insights AI"])

# Injected by init_router (matches admin.py / categories.py pattern)
db = None
require_admin = None


def init_router(database, admin_checker):
    """Called from server.py to inject the MongoDB db and admin-auth dependency."""
    global db, require_admin
    db = database
    require_admin = admin_checker


# ========== In-memory cache (1h TTL) — Gemini calls cost money ==========
_CACHE: dict[str, tuple[datetime, Any]] = {}
_CACHE_TTL_SECONDS = 3600


def _cache_get(key: str):
    entry = _CACHE.get(key)
    if not entry:
        return None
    cached_at, data = entry
    if (datetime.utcnow() - cached_at).total_seconds() > _CACHE_TTL_SECONDS:
        _CACHE.pop(key, None)
        return None
    return data


def _cache_set(key: str, data: Any):
    _CACHE[key] = (datetime.utcnow(), data)


# ========== Response models ==========
class ActionCard(BaseModel):
    type: str  # "urgent" | "info" | "success"
    icon: str
    title: str
    description: str
    primary_label: str
    primary_action: str
    secondary_label: Optional[str] = None
    secondary_action: Optional[str] = None
    meta: Optional[str] = None


class FestivalItem(BaseModel):
    name: str
    name_hi: str
    icon: str
    date_iso: str
    date_display: str
    days_away: int
    suggested_products: List[str]
    demand_multiplier: Optional[str] = None


class Kpi(BaseModel):
    label: str
    value: str
    delta_pct: Optional[float] = None
    trend: str  # "up" | "down" | "flat"


class AiSummaryResponse(BaseModel):
    generated_at: str
    cache_hit: bool
    today: dict
    panchang: Optional[dict] = None
    brief_html: str
    actions: List[ActionCard]
    kpis: List[Kpi]
    top_products: List[dict]
    upcoming_festivals: List[FestivalItem]


# ========== Festival calendar (next 90 days, major Hindu festivals) ==========
FESTIVAL_CALENDAR = [
    # 2026
    {"name": "Mokshada Ekadashi", "name_hi": "मोक्षदा एकादशी",
     "date": "2026-12-14", "icon": "🌿",
     "suggested_products": ["Tulsi mala", "Geeta cover", "Yantra"],
     "demand_multiplier": "4x demand"},
    {"name": "Dhanu Sankranti", "name_hi": "धनु संक्रांति",
     "date": "2026-12-15", "icon": "☀️",
     "suggested_products": ["Donation items", "Pooja thali"]},
    {"name": "Saphala Ekadashi", "name_hi": "सफला एकादशी",
     "date": "2026-12-29", "icon": "🪷",
     "suggested_products": ["Tulsi items", "Pooja essentials"]},
    # 2027
    {"name": "Makar Sankranti", "name_hi": "मकर संक्रांति",
     "date": "2027-01-14", "icon": "🪔",
     "suggested_products": ["Sun dev idol", "Til gud", "Patang"]},
    {"name": "Vasant Panchami", "name_hi": "वसंत पंचमी",
     "date": "2027-01-23", "icon": "📿",
     "suggested_products": ["Saraswati idol", "Yellow poshaks", "Books"]},
    {"name": "Maha Shivratri", "name_hi": "महाशिवरात्री",
     "date": "2027-02-25", "icon": "🕉️",
     "suggested_products": ["Shivling", "Rudraksha", "Bel patra"]},
    {"name": "Holi", "name_hi": "होली",
     "date": "2027-03-13", "icon": "🎨",
     "suggested_products": ["Krishna poshak", "Gulal"]},
    {"name": "Ram Navami", "name_hi": "राम नवमी",
     "date": "2027-04-15", "icon": "🏹",
     "suggested_products": ["Ram idol", "Hanuman chalisa"]},
]


def _calculate_upcoming_festivals(days_ahead: int = 90) -> List[FestivalItem]:
    today = date_cls.today()
    out: List[FestivalItem] = []
    for fest in FESTIVAL_CALENDAR:
        fest_date = datetime.strptime(fest["date"], "%Y-%m-%d").date()
        delta = (fest_date - today).days
        if delta < 0 or delta > days_ahead:
            continue
        out.append(FestivalItem(
            name=fest["name"],
            name_hi=fest["name_hi"],
            icon=fest["icon"],
            date_iso=fest["date"],
            date_display=fest_date.strftime("%a, %d %b"),
            days_away=delta,
            suggested_products=fest["suggested_products"],
            demand_multiplier=fest.get("demand_multiplier"),
        ))
    out.sort(key=lambda f: f.days_away)
    return out


# ========== Business data gathering ==========
async def _safe_find(collection_name: str, query: dict, limit: int = 500):
    try:
        return await db[collection_name].find(query).to_list(limit)
    except Exception:
        return []


async def _gather_context() -> dict:
    now = datetime.utcnow()
    seven_days_ago = now - timedelta(days=7)
    fourteen_days_ago = now - timedelta(days=14)

    orders_7d = await _safe_find("orders", {"created_at": {"$gte": seven_days_ago}})
    orders_prev = await _safe_find("orders", {
        "created_at": {"$gte": fourteen_days_ago, "$lt": seven_days_ago}
    })

    def _active(orders):
        return [o for o in orders if o.get("status") not in ("cancelled", "failed")]

    o7 = _active(orders_7d)
    op = _active(orders_prev)

    revenue_7d = sum(float(o.get("total", 0) or o.get("total_amount", 0) or 0) for o in o7)
    revenue_prev = sum(float(o.get("total", 0) or o.get("total_amount", 0) or 0) for o in op)
    rev_delta = ((revenue_7d - revenue_prev) / revenue_prev * 100) if revenue_prev else 0.0

    orders_delta = ((len(o7) - len(op)) / len(op) * 100) if op else 0.0
    aov = (revenue_7d / len(o7)) if o7 else 0.0

    # Top products by revenue from order items
    product_sales: dict[str, float] = {}
    for order in o7:
        for item in order.get("items", []):
            pid = str(item.get("product_id") or item.get("id") or "")
            if not pid:
                continue
            price = float(item.get("price", 0) or 0)
            qty = int(item.get("quantity", 1) or 1)
            product_sales[pid] = product_sales.get(pid, 0.0) + price * qty

    top_ids = sorted(product_sales.items(), key=lambda x: x[1], reverse=True)[:5]
    top_products = []
    for pid, rev in top_ids:
        product = None
        try:
            product = await db["products"].find_one({"$or": [{"_id": pid}, {"id": pid}]})
        except Exception:
            pass
        top_products.append({
            "name": (product or {}).get("name", f"Product {pid[:8]}"),
            "revenue": round(rev, 2),
        })

    # Abandoned carts (any cart active in last 24h not marked converted)
    one_day_ago = now - timedelta(days=1)
    abandoned = await _safe_find("carts", {
        "updated_at": {"$gte": one_day_ago},
        "converted": {"$ne": True},
    }, limit=100)
    if not abandoned:
        abandoned = await _safe_find("abandoned_carts",
                                     {"updated_at": {"$gte": one_day_ago}}, limit=100)
    abandoned_value = sum(float(c.get("total", 0) or 0) for c in abandoned)

    # Low stock
    low_stock = await _safe_find("products", {"stock": {"$lte": 5, "$gt": 0}}, limit=20)
    if not low_stock:
        low_stock = await _safe_find("products",
                                     {"inventory": {"$lte": 5, "$gt": 0}}, limit=20)

    upcoming = _calculate_upcoming_festivals()

    return {
        "revenue_7d": revenue_7d,
        "revenue_delta_pct": round(rev_delta, 1),
        "orders_7d": len(o7),
        "orders_delta_pct": round(orders_delta, 1),
        "aov": round(aov, 0),
        "top_products": top_products,
        "abandoned_carts_count": len(abandoned),
        "abandoned_carts_value": round(abandoned_value, 0),
        "low_stock": [
            {"name": p.get("name", "Unknown"),
             "stock": int(p.get("stock") or p.get("inventory") or 0)}
            for p in low_stock[:5]
        ],
        "low_stock_count": len(low_stock),
        "upcoming_festivals": upcoming,
    }


# ========== Gemini brief generation ==========
_BRIEF_PROMPT = """You are a business coach for an Indian e-commerce store called "Paridhaan Creations".
Store sells: Hindu handicrafts, pooja articles, and Laddu Gopal (Krishna) dresses.
Owner's name: Priyank.

Write a warm, concise business brief (3 short paragraphs, under 150 words TOTAL) in
Hinglish (casual Hindi+English mix, like a friendly business coach).

DATA (last 7 days):
- Revenue: ₹{revenue_7d:,.0f}  ({revenue_delta_pct:+.0f}% vs previous week)
- Orders: {orders_7d}  ({orders_delta_pct:+.0f}% vs previous week)
- AOV: ₹{aov:,.0f}
- Top products: {top_products_str}
- Low stock items: {low_stock_str}
- Abandoned carts: {abandoned_carts_count} (worth ₹{abandoned_carts_value:,.0f})

Today's Panchang:
- Tithi: {tithi}
- Nakshatra: {nakshatra}

Upcoming festivals (next 30 days):
{festivals_str}

OUTPUT FORMAT (HTML ONLY, nothing else):
<p>Namaste Priyank 🙏 — [paragraph 1: overall performance with key numbers, warm tone. Use <strong> around numbers/names.]</p>
<p>⚠️ <strong>Urgent:</strong> [paragraph 2: ONE pressing concern needing action TODAY — stock or abandoned carts]</p>
<p>💡 <strong>Opportunity:</strong> [paragraph 3: ONE opportunity — upcoming festival or product trend]</p>

Keep it tight. Only HTML output, no other text, no code fences."""


async def _generate_brief(ctx: dict, panchang: Optional[dict]) -> str:
    if not _HAS_LLM or not os.environ.get("GEMINI_API_KEY"):
        return _fallback_brief(ctx)

    top_products_str = ", ".join(p["name"] for p in ctx["top_products"][:3]) or "no sales yet this week"
    low_stock_str = ", ".join(f"{i['name']} ({i['stock']} left)" for i in ctx["low_stock"][:3]) or "all good"
    festivals_str = "\n".join(
        f"- {f.name} ({f.days_away} days away) — boost products: {', '.join(f.suggested_products[:2])}"
        for f in ctx["upcoming_festivals"][:3]
    ) or "No major festivals in next 30 days"

    tithi = (panchang or {}).get("tithi", {}).get("name", "N/A") if panchang else "N/A"
    nakshatra = (panchang or {}).get("nakshatra", {}).get("name", "N/A") if panchang else "N/A"

    prompt = _BRIEF_PROMPT.format(
        revenue_7d=ctx["revenue_7d"],
        revenue_delta_pct=ctx["revenue_delta_pct"],
        orders_7d=ctx["orders_7d"],
        orders_delta_pct=ctx["orders_delta_pct"],
        aov=ctx["aov"],
        top_products_str=top_products_str,
        low_stock_str=low_stock_str,
        abandoned_carts_count=ctx["abandoned_carts_count"],
        abandoned_carts_value=ctx["abandoned_carts_value"],
        tithi=tithi,
        nakshatra=nakshatra,
        festivals_str=festivals_str,
    )

    try:
        chat = LlmChat(
            api_key=os.environ["GEMINI_API_KEY"],
            provider="gemini",
            model="gemini-2.0-flash-exp",
            session_id="admin-brief",
        )
        response = await chat.send_message(UserMessage(content=prompt))
        text = (response or "").strip()
        # Strip markdown code fences if Gemini added them
        if text.startswith("```"):
            text = text.strip("`").split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        if "<p>" not in text:
            return _fallback_brief(ctx)
        return text
    except Exception as e:
        print(f"[admin_insights] Gemini call failed: {e}")
        return _fallback_brief(ctx)


def _fallback_brief(ctx: dict) -> str:
    rev_txt = f"₹{ctx['revenue_7d']:,.0f}" if ctx['revenue_7d'] else "no revenue yet"
    delta_txt = f"({ctx['revenue_delta_pct']:+.0f}% WoW)" if ctx['revenue_7d'] else ""
    top_name = ctx["top_products"][0]["name"] if ctx["top_products"] else "—"

    urgent = "All inventory healthy, no abandoned carts to recover right now."
    if ctx["low_stock_count"]:
        items = ", ".join(i["name"] for i in ctx["low_stock"][:2])
        urgent = f"<strong>{ctx['low_stock_count']} products</strong> running low on stock — {items}. Restock jaldi karo."
    elif ctx["abandoned_carts_count"]:
        urgent = (f"<strong>{ctx['abandoned_carts_count']} abandoned carts</strong> worth "
                  f"₹{ctx['abandoned_carts_value']:,.0f} — WhatsApp reminder bhejo.")

    opp = "Koi upcoming festival nahi 30 din me — content calendar pe focus karo."
    if ctx["upcoming_festivals"]:
        f = ctx["upcoming_festivals"][0]
        opp = (f"<strong>{f.name}</strong> sirf {f.days_away} din dur hai. "
               f"Suggested products: {', '.join(f.suggested_products[:2])}. "
               f"Telegram channel pe broadcast karo.")

    return (
        f"<p>Namaste Priyank 🙏 — Pichle 7 din me <strong>{rev_txt}</strong> {delta_txt}, "
        f"<strong>{ctx['orders_7d']} orders</strong>. Top seller: <strong>{top_name}</strong>.</p>"
        f"<p>⚠️ <strong>Urgent:</strong> {urgent}</p>"
        f"<p>💡 <strong>Opportunity:</strong> {opp}</p>"
    )


# ========== Action card builder ==========
def _build_actions(ctx: dict) -> List[ActionCard]:
    cards: List[ActionCard] = []

    if ctx["abandoned_carts_count"]:
        cards.append(ActionCard(
            type="urgent", icon="shopping-cart",
            title=f"{ctx['abandoned_carts_count']} abandoned carts — ₹{ctx['abandoned_carts_value']:,.0f} potential",
            description="Customers have left items in their cart. Send WhatsApp reminder with 10% discount code.",
            primary_label="Send WhatsApp", primary_action="send_abandoned_wa",
            secondary_label="Preview", secondary_action="preview_wa_message",
            meta="Est. recovery: 35%",
        ))

    if ctx["low_stock_count"]:
        items = ", ".join(i["name"] for i in ctx["low_stock"][:2])
        cards.append(ActionCard(
            type="info", icon="package",
            title=f"{ctx['low_stock_count']} products low on stock",
            description=f"Items like {items} are running out. Contact suppliers or temporarily hide them.",
            primary_label="Review inventory", primary_action="view_low_stock",
        ))

    if ctx["upcoming_festivals"] and ctx["upcoming_festivals"][0].days_away <= 10:
        f = ctx["upcoming_festivals"][0]
        cards.append(ActionCard(
            type="success", icon="megaphone",
            title=f"{f.name} promo broadcast ready",
            description=f"Festival in {f.days_away} days. Launch broadcast on Telegram channel + WhatsApp.",
            primary_label="Launch Broadcast", primary_action=f"launch_festival_promo:{f.name}",
            secondary_label="Edit copy", secondary_action="edit_broadcast_copy",
            meta="Reaches Telegram subs + WhatsApp list",
        ))

    return cards


def _trend_of(pct: Optional[float]) -> str:
    if pct is None:
        return "flat"
    if pct > 2:
        return "up"
    if pct < -2:
        return "down"
    return "flat"


# ========== Main endpoint ==========
@router.get("/ai-summary", response_model=AiSummaryResponse)
async def ai_summary(
    force: bool = False,
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None),
):
    """AI-generated business brief + action cards + festival list. Admin only."""
    if require_admin is None:
        raise HTTPException(status_code=503, detail="Router not initialized")
    # Enforce admin (matches admin.py pattern)
    await require_admin(authorization=authorization, session_token=session_token)

    cache_key = "ai_summary_v1"
    if not force:
        cached = _cache_get(cache_key)
        if cached is not None:
            return AiSummaryResponse(**{**cached.dict(), "cache_hit": True})

    ctx = await _gather_context()

    # Try to fetch today's panchang (reuse existing panchang_service)
    panchang = None
    if _HAS_PANCHANG:
        try:
            panchang = compute_panchang(date_cls.today().isoformat(), "Delhi")
        except Exception as e:
            print(f"[admin_insights] Panchang fetch failed: {e}")

    brief_html = await _generate_brief(ctx, panchang)
    actions = _build_actions(ctx)

    today = date_cls.today()
    today_info = {
        "date_iso": today.isoformat(),
        "date_display": today.strftime("%a, %d %b %Y"),
        "weekday_hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार",
                       "शुक्रवार", "शनिवार", "रविवार"][today.weekday()],
    }

    kpis = [
        Kpi(label="Revenue · 7d", value=f"₹{ctx['revenue_7d']:,.0f}",
            delta_pct=ctx["revenue_delta_pct"], trend=_trend_of(ctx["revenue_delta_pct"])),
        Kpi(label="Orders · 7d", value=str(ctx["orders_7d"]),
            delta_pct=ctx["orders_delta_pct"], trend=_trend_of(ctx["orders_delta_pct"])),
        Kpi(label="AOV · 7d", value=f"₹{ctx['aov']:,.0f}", trend="flat"),
        Kpi(label="Low Stock", value=str(ctx["low_stock_count"]),
            trend="down" if ctx["low_stock_count"] > 2 else "flat"),
    ]

    response = AiSummaryResponse(
        generated_at=datetime.utcnow().isoformat() + "Z",
        cache_hit=False,
        today=today_info,
        panchang=panchang,
        brief_html=brief_html,
        actions=actions,
        kpis=kpis,
        top_products=ctx["top_products"],
        upcoming_festivals=ctx["upcoming_festivals"],
    )
    _cache_set(cache_key, response)
    return response
