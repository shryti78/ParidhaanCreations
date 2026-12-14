"""
Festival service — accurate Hindu festival dates for the admin insights panel.

The previous implementation used a hand-typed FESTIVAL_CALENDAR with dates
that were simply wrong (it showed "Mokshada Ekadashi — Today" on 14 Dec 2026
when the real Mokshada Ekadashi is 20 Dec; 7 of 8 hardcoded dates were off).

This splits festivals into two groups by how reliably we can date them:

1. EKADASHIS — computed astronomically from the tithi (Moon-Sun elongation).
   An Ekadashi is simply the 11th tithi of each paksha (tithi number 11 or
   26 at sunrise). This is unambiguous and auto-updates every year, so it is
   computed, never hardcoded. Ekadashis matter most commercially for a pooja
   store (fasting days → tulsi / pooja-item demand).

2. MAJOR NAMED FESTIVALS — Shivratri, Holi, Makar Sankranti, etc. Their exact
   observed date depends on muhurat conventions (nishita kaal, purnima-vyapini
   rules) and lunar-month naming that a simple sunrise-tithi calc gets wrong by
   a day or by a whole month. These are taken from a VERIFIED table sourced
   from Drik Panchang (New Delhi). The table is explicitly year-bound and must
   be reviewed annually — see MAJOR_FESTIVALS below.

compute_festivals() merges both, de-dupes, filters to the window and sorts.
"""
from __future__ import annotations

import logging
from datetime import date as date_cls, datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

try:
    import swisseph as swe
    swe.set_ephe_path("")
    swe.set_sid_mode(swe.SIDM_LAHIRI)
    _SWE_OK = True
except Exception as e:  # pragma: no cover
    logger.warning("pyswisseph unavailable in festival_service: %s", e)
    swe = None  # type: ignore
    _SWE_OK = False

# Vrindavan (store's home) — festival tithi at sunrise. A ~6am local proxy for
# sunrise is accurate to the day for Ekadashi determination across India.
_LAT, _LNG, _TZ = 27.58, 77.70, 5.5

TITHI_NAMES_EN = [
    "Pratipada", "Dwitiya", "Tritiya", "Chaturthi", "Panchami", "Shashthi",
    "Saptami", "Ashtami", "Navami", "Dashami", "Ekadashi", "Dwadashi",
    "Trayodashi", "Chaturdashi", "Purnima",
]

EKADASHI_PRODUCTS = ["Tulsi mala", "Pooja thali", "Geeta / bhagwat items"]

# ---------------------------------------------------------------------------
# Verified major festivals — Drik Panchang (New Delhi). REVIEW EVERY YEAR.
# Dates confirmed against drikpanchang.com for 2026-2027. When the current
# date passes the last entry, the panel still shows computed Ekadashis; add
# the next year's rows here (same source) to restore the named festivals.
# ---------------------------------------------------------------------------
MAJOR_FESTIVALS = [
    {"name": "Dhanu Sankranti", "name_hi": "धनु संक्रांति", "date": "2026-12-16",
     "icon": "☀️", "products": ["Donation items", "Pooja thali"]},
    {"name": "Makar Sankranti", "name_hi": "मकर संक्रांति", "date": "2027-01-15",
     "icon": "🪔", "products": ["Sun dev idol", "Til gud", "Patang"],
     "demand": "High demand"},
    {"name": "Vasant Panchami", "name_hi": "वसंत पंचमी", "date": "2027-02-11",
     "icon": "📿", "products": ["Saraswati idol", "Yellow poshaks", "Books"],
     "demand": "High demand"},
    {"name": "Kumbha Sankranti", "name_hi": "कुंभ संक्रांति", "date": "2027-02-12",
     "icon": "☀️", "products": ["Donation items", "Pooja thali"]},
    {"name": "Maha Shivratri", "name_hi": "महाशिवरात्रि", "date": "2027-03-06",
     "icon": "🕉️", "products": ["Shivling", "Rudraksha", "Bel patra"],
     "demand": "4x demand"},
    {"name": "Holika Dahan", "name_hi": "होलिका दहन", "date": "2027-03-21",
     "icon": "🔥", "products": ["Pooja samagri", "Gulal"]},
    {"name": "Holi", "name_hi": "होली", "date": "2027-03-22",
     "icon": "🎨", "products": ["Krishna poshak", "Gulal"], "demand": "High demand"},
    {"name": "Chaitra Navratri", "name_hi": "चैत्र नवरात्रि", "date": "2027-04-07",
     "icon": "🌺", "products": ["Mata chunri", "Kalash", "Akhand jyot"],
     "demand": "High demand"},
    {"name": "Ram Navami", "name_hi": "राम नवमी", "date": "2027-04-14",
     "icon": "🏹", "products": ["Ram idol", "Hanuman chalisa"], "demand": "High demand"},
]


def _tithi_number(d: date_cls) -> Optional[int]:
    """Tithi (1-30) at ~sunrise for the given date, or None if swe missing."""
    if not _SWE_OK:
        return None
    jd = swe.julday(d.year, d.month, d.day, 6.0 - _TZ)  # ~6am local → UT
    sun = swe.calc_ut(jd, swe.SUN)[0][0]
    moon = swe.calc_ut(jd, swe.MOON)[0][0]
    diff = (moon - sun) % 360.0
    return int(diff // 12) + 1  # 1..30


def _compute_ekadashis(start: date_cls, days_ahead: int) -> list[dict]:
    """Every Ekadashi (tithi 11 Shukla / 26 Krishna) in the window."""
    out = []
    if not _SWE_OK:
        return out
    prev_t = None  # dedupe: an Ekadashi tithi can span two sunrises; keep the
                   # first day only (that's the observed vrat date).
    for i in range(days_ahead + 1):
        d = start + timedelta(days=i)
        t = _tithi_number(d)
        if t in (11, 26) and t != prev_t:
            paksha = "Shukla" if t == 11 else "Krishna"
            paksha_hi = "शुक्ल" if t == 11 else "कृष्ण"
            out.append({
                "name": "Ekadashi",
                "name_hi": f"एकादशी ({paksha_hi} पक्ष)",
                "date": d.isoformat(),
                "icon": "🌿",
                "products": EKADASHI_PRODUCTS,
                "demand": "Fasting day · high pooja demand",
                "_note": f"{paksha} Paksha Ekadashi",
            })
        prev_t = t
    return out


def compute_festivals(days_ahead: int = 90, today: Optional[date_cls] = None) -> list[dict]:
    """
    Merged, de-duplicated, date-sorted festival list for the next `days_ahead`
    days: astronomically-computed Ekadashis + verified major festivals.

    Returns a list of dicts: name, name_hi, icon, date_iso, date_display,
    days_away, suggested_products, demand_multiplier.
    """
    today = today or date_cls.today()
    horizon = today + timedelta(days=days_ahead)

    # Major festivals in window (verified table)
    items: dict[str, dict] = {}  # keyed by date to let majors win over Ekadashi
    for f in MAJOR_FESTIVALS:
        fd = datetime.strptime(f["date"], "%Y-%m-%d").date()
        if today <= fd <= horizon:
            items[f["date"]] = {
                "name": f["name"], "name_hi": f["name_hi"], "icon": f["icon"],
                "date": f["date"], "products": f["products"],
                "demand": f.get("demand"),
            }

    # Computed Ekadashis — only add if that date isn't already a named major
    for e in _compute_ekadashis(today, days_ahead):
        items.setdefault(e["date"], e)

    # Build output sorted by date
    out = []
    for iso in sorted(items.keys()):
        it = items[iso]
        fd = datetime.strptime(iso, "%Y-%m-%d").date()
        out.append({
            "name": it["name"],
            "name_hi": it["name_hi"],
            "icon": it["icon"],
            "date_iso": iso,
            "date_display": fd.strftime("%a, %d %b"),
            "days_away": (fd - today).days,
            "suggested_products": it.get("products", []),
            "demand_multiplier": it.get("demand"),
        })
    return out
