"""
Geocoding service — resolve any place name on earth to coordinates + timezone.

Why this exists
---------------
panchang_service ships a hand-typed CITIES dict. Every birth place missing from
it silently fell back to New Delhi, and a wrong birth place moves the Ascendant,
so the whole chart and its reading were built on the wrong coordinates. Users hit
this with Dadri, then Hathras — and a hand-typed list will never be complete;
India alone has thousands of towns, and typing coordinates by hand is the same
class of bug that put seven wrong dates in the festival calendar.

So instead of a longer list, this resolves places properly:

    curated overrides  ->  MongoDB cache  ->  Open-Meteo geocoding API

  * Curated overrides keep the pilgrimage towns and common aliases ("bombay",
    "vrindavan") instant and exact, and keep the service working offline.
  * The MongoDB cache means each distinct place is geocoded once, ever.
  * Open-Meteo's geocoding API is free, needs no API key for non-commercial use,
    and returns an IANA timezone alongside the coordinates.

Timezone handling is better than the old fixed-offset table: Open-Meteo returns
an IANA zone ("Asia/Kolkata", "Europe/London") and we convert it to a UTC offset
*at the birth moment* via zoneinfo, so a birth in London in July gets BST (+1)
and one in January gets GMT (0). The old table would have used one fixed number
for both.

Everything degrades safely. No DB, no network, or a place that genuinely cannot
be found all fall back to the offline table, and the caller is told which source
answered so the UI can be honest about it.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

try:
    import httpx
    _HTTPX_OK = True
except Exception:  # pragma: no cover
    httpx = None  # type: ignore
    _HTTPX_OK = False

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
CACHE_COLLECTION = "geocode_cache"
_HTTP_TIMEOUT = 6.0

# Open-Meteo feature codes we consider "a place someone is born in", best first.
# PPLC capital, PPLA..PPLA4 admin seats, PPL generic populated place, PPLX section.
_PLACE_RANK = {
    "PPLC": 0, "PPLA": 1, "PPLA2": 2, "PPLA3": 3, "PPLA4": 4,
    "PPL": 5, "PPLX": 6, "PPLL": 7, "PPLS": 8,
}


def _normalise(raw: str) -> str:
    """Lower-case, collapse whitespace, drop punctuation noise for cache keys."""
    s = (raw or "").strip().lower()
    s = re.sub(r"[^\w\s,.-]", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _query_variants(raw: str) -> list[str]:
    """
    Progressive fallbacks for a free-text place.

    "Hathras, Uttar Pradesh, India" ->
        ["hathras, uttar pradesh, india", "hathras, uttar pradesh", "hathras"]

    Open-Meteo accepts "name, qualifier", so the full string is tried first and
    the bare town name last — the bare name is the one most likely to match, but
    the qualified form disambiguates duplicates like Hyderabad IN vs Hyderabad PK.
    """
    s = _normalise(raw)
    if not s:
        return []
    parts = [p.strip() for p in s.split(",") if p.strip()]
    variants: list[str] = []
    for end in range(len(parts), 0, -1):
        v = ", ".join(parts[:end])
        if v and v not in variants:
            variants.append(v)
    return variants


def _country_hint(raw: str) -> Optional[str]:
    """Pull an ISO country code out of the tail of the query, when obvious."""
    s = _normalise(raw)
    tail = s.split(",")[-1].strip() if "," in s else ""
    hints = {
        "india": "IN", "bharat": "IN", "in": "IN",
        "usa": "US", "united states": "US", "us": "US", "america": "US",
        "uk": "GB", "united kingdom": "GB", "england": "GB", "britain": "GB",
        "uae": "AE", "united arab emirates": "AE",
        "canada": "CA", "australia": "AU", "singapore": "SG",
        "nepal": "NP", "pakistan": "PK", "bangladesh": "BD", "sri lanka": "LK",
    }
    return hints.get(tail)


def _tz_offset_hours(tz_name: str, at: Optional[datetime] = None) -> float:
    """
    UTC offset in hours for an IANA zone, evaluated at a specific moment so
    historical DST is handled (a July birth in London is +1, January is 0).
    """
    try:
        zone = ZoneInfo(tz_name)
        moment = at or datetime.now()
        if moment.tzinfo is not None:
            moment = moment.replace(tzinfo=None)
        off = zone.utcoffset(moment)
        return round(off.total_seconds() / 3600.0, 2) if off else 0.0
    except Exception as e:
        logger.warning("Timezone %s could not be resolved: %s", tz_name, e)
        return 0.0


def _score(result: dict, want_country: Optional[str]) -> tuple:
    """Rank candidates: country match, then place importance, then population."""
    cc = (result.get("country_code") or "").upper()
    country_miss = 0 if (not want_country or cc == want_country) else 1
    rank = _PLACE_RANK.get(result.get("feature_code") or "", 9)
    pop = result.get("population") or 0
    return (country_miss, rank, -pop)


def _format_label(r: dict) -> str:
    """'Hathras, Uttar Pradesh, India' from an Open-Meteo result."""
    bits = [r.get("name")]
    if r.get("admin1") and r.get("admin1") != r.get("name"):
        bits.append(r["admin1"])
    if r.get("country"):
        bits.append(r["country"])
    return ", ".join(b for b in bits if b)


async def _call_open_meteo(query: str, want_country: Optional[str]) -> Optional[dict]:
    """One geocoding request. Returns the best candidate, or None."""
    if not _HTTPX_OK:
        return None
    params = {"name": query, "count": 10, "language": "en", "format": "json"}
    if want_country:
        params["countryCode"] = want_country
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            resp = await client.get(GEOCODE_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        logger.warning("Geocoding request failed for %r: %s", query, e)
        return None

    results = data.get("results") or []
    if not results:
        return None
    return sorted(results, key=lambda r: _score(r, want_country))[0]


async def geocode(
    place: str,
    db=None,
    at: Optional[datetime] = None,
) -> Optional[dict]:
    """
    Resolve a free-text place to coordinates and a UTC offset.

    Returns {lat, lng, tz_offset, tz_name, label, source} or None when the place
    cannot be resolved at all (the caller then uses its own offline fallback).

    `at` is the moment the offset should be computed for — pass the birth
    datetime so historical DST is applied correctly.
    """
    variants = _query_variants(place)
    if not variants:
        return None

    cache_key = variants[0]
    want_country = _country_hint(place)

    # --- 1. MongoDB cache -------------------------------------------------
    if db is not None:
        try:
            hit = await db[CACHE_COLLECTION].find_one({"_id": cache_key})
            if hit and hit.get("lat") is not None:
                return {
                    "lat": hit["lat"],
                    "lng": hit["lng"],
                    "tz_name": hit.get("tz_name") or "UTC",
                    "tz_offset": _tz_offset_hours(hit.get("tz_name") or "UTC", at),
                    "label": hit.get("label") or place,
                    "source": "cache",
                }
        except Exception as e:
            logger.warning("Geocode cache read failed: %s", e)

    # --- 2. Open-Meteo, most specific query first -------------------------
    best = None
    for q in variants:
        best = await _call_open_meteo(q, want_country)
        if best:
            break
        # A country-filtered miss may still match without the filter
        if want_country:
            best = await _call_open_meteo(q, None)
            if best:
                break
    if not best:
        return None

    tz_name = best.get("timezone") or "UTC"
    out = {
        "lat": round(float(best["latitude"]), 4),
        "lng": round(float(best["longitude"]), 4),
        "tz_name": tz_name,
        "tz_offset": _tz_offset_hours(tz_name, at),
        "label": _format_label(best),
        "source": "open-meteo",
    }

    # --- 3. Cache forever — a town's coordinates do not move ---------------
    if db is not None:
        try:
            await db[CACHE_COLLECTION].update_one(
                {"_id": cache_key},
                {"$set": {
                    "lat": out["lat"], "lng": out["lng"],
                    "tz_name": tz_name, "label": out["label"],
                    "query": place,
                    "cached_at": datetime.utcnow().isoformat(),
                }},
                upsert=True,
            )
        except Exception as e:
            logger.warning("Geocode cache write failed: %s", e)

    return out


async def resolve_place(
    place: str,
    db=None,
    at: Optional[datetime] = None,
) -> tuple[float, float, float, str, str]:
    """
    Convenience wrapper used by the astro endpoints.

    Returns (lat, lng, tz_offset_hours, label, source). Always returns something:
    curated table -> cache/API -> offline table -> New Delhi, in that order, with
    `source` naming which one answered so the UI can say so honestly.
    """
    from panchang_service import CITIES, resolve_location

    # Curated overrides win: instant, exact, and work with no network at all.
    key = _normalise(place).split(",")[0].strip()
    if key in CITIES:
        lat, lng, tz = CITIES[key]
        return lat, lng, tz, key.title(), "curated"

    hit = await geocode(place, db=db, at=at)
    if hit:
        return hit["lat"], hit["lng"], hit["tz_offset"], hit["label"], hit["source"]

    # Offline table does its own fuzzy matching and ultimately falls back to Delhi.
    lat, lng, tz, label = resolve_location(place or "")
    return lat, lng, tz, label, "offline"
