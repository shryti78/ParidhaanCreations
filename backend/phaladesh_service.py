"""
Phaladesh service — classical Vedic chart interpretation, computed not guessed.

Takes the chart that kundli_service.compute_kundli() produces and derives the
reading from classical rules only. Nothing here asks an LLM what a chart means:
every statement traces to a deterministic rule (dignity tables, yoga
definitions, dosha conditions, house lordships, dasha lord placement), the same
discipline panchang_service and festival_service follow.

What it computes
  1. Graha bala  — each planet's dignity (exalted / debilitated / own /
     moolatrikona / friend / enemy / neutral sign) and a 0-100 strength score.
  2. Yogas       — Panch Mahapurusha (Ruchaka/Bhadra/Hamsa/Malavya/Sasa),
     Gaja Kesari, Budhaditya, Chandra-Mangal, Sunapha/Anapha/Durudhara,
     Kemadruma, Vipreet Raja Yoga, Kendra-Trikona Raja Yoga, Neecha Bhanga.
  3. Doshas      — Mangal (Manglik), Kaal Sarp, Sade Sati (live Saturn transit).
  4. Bhava phala — lagna lord, career (10th), marriage (7th), wealth (2nd/11th),
     education (5th), fortune (9th): lord placement and what it classically says.
  5. Dasha phala — the running Vimshottari Mahadasha lord read through its own
     dignity, house and lordships.

Everything returns structured data with a short, plain reading attached, so the
UI can render facts and sentences without a model inventing either.

Sources are the standard classical rules (Brihat Parashara Hora Shastra /
Phaladeepika as commonly codified). Where traditions differ — Rahu/Ketu
exaltation, Manglik houses — the widely used North-Indian convention is taken
and noted in a comment.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

try:
    import swisseph as swe
    swe.set_ephe_path("")
    swe.set_sid_mode(swe.SIDM_LAHIRI)
    _SWE_OK = True
except Exception as e:  # pragma: no cover
    logger.warning("pyswisseph unavailable in phaladesh_service: %s", e)
    swe = None  # type: ignore
    _SWE_OK = False


# ===========================================================================
# Reference tables
# ===========================================================================
RASHIS_EN = [
    "Mesha", "Vrishabha", "Mithuna", "Karka", "Simha", "Kanya",
    "Tula", "Vrishchika", "Dhanu", "Makara", "Kumbha", "Meena",
]
RASHIS_HI = [
    "मेष", "वृषभ", "मिथुन", "कर्क", "सिंह", "कन्या",
    "तुला", "वृश्चिक", "धनु", "मकर", "कुंभ", "मीन",
]
RASHI_LORDS = [
    "Mangal", "Shukra", "Budha", "Chandra", "Surya", "Budha",
    "Shukra", "Mangal", "Guru", "Shani", "Shani", "Guru",
]

# English planet name (as kundli_service emits) -> Sanskrit key (as RASHI_LORDS uses)
EN_TO_SANSKRIT = {
    "Sun": "Surya", "Moon": "Chandra", "Mars": "Mangal", "Mercury": "Budha",
    "Jupiter": "Guru", "Venus": "Shukra", "Saturn": "Shani",
    "Rahu": "Rahu", "Ketu": "Ketu",
}
SANSKRIT_TO_EN = {v: k for k, v in EN_TO_SANSKRIT.items()}

PLANET_HI = {
    "Sun": "सूर्य", "Moon": "चंद्र", "Mars": "मंगल", "Mercury": "बुध",
    "Jupiter": "गुरु", "Venus": "शुक्र", "Saturn": "शनि",
    "Rahu": "राहु", "Ketu": "केतु",
}

# Exaltation sign index + deep-exaltation degree within that sign.
# Rahu/Ketu: North-Indian convention (Rahu uccha in Vrishabha, Ketu in Vrishchika).
EXALTATION = {
    "Sun": (0, 10), "Moon": (1, 3), "Mars": (9, 28), "Mercury": (5, 15),
    "Jupiter": (3, 5), "Venus": (11, 27), "Saturn": (6, 20),
    "Rahu": (1, 20), "Ketu": (7, 20),
}
# Debilitation is always the opposite sign
DEBILITATION = {p: ((s + 6) % 12, d) for p, (s, d) in EXALTATION.items()}

OWN_SIGNS = {
    "Sun": [4], "Moon": [3], "Mars": [0, 7], "Mercury": [2, 5],
    "Jupiter": [8, 11], "Venus": [1, 6], "Saturn": [9, 10],
    "Rahu": [], "Ketu": [],
}

# Moolatrikona: (sign index, start degree, end degree)
MOOLATRIKONA = {
    "Sun": (4, 0, 20), "Moon": (1, 4, 20), "Mars": (0, 0, 12),
    "Mercury": (5, 16, 20), "Jupiter": (8, 0, 10), "Venus": (6, 0, 15),
    "Saturn": (10, 0, 20),
}

# Naisargika (natural) friendship
FRIENDS = {
    "Sun": {"Moon", "Mars", "Jupiter"},
    "Moon": {"Sun", "Mercury"},
    "Mars": {"Sun", "Moon", "Jupiter"},
    "Mercury": {"Sun", "Venus"},
    "Jupiter": {"Sun", "Moon", "Mars"},
    "Venus": {"Mercury", "Saturn"},
    "Saturn": {"Mercury", "Venus"},
    "Rahu": {"Venus", "Saturn", "Mercury"},
    "Ketu": {"Mars", "Venus", "Saturn"},
}
ENEMIES = {
    "Sun": {"Venus", "Saturn"},
    "Moon": set(),
    "Mars": {"Mercury"},
    "Mercury": {"Moon"},
    "Jupiter": {"Mercury", "Venus"},
    "Venus": {"Sun", "Moon"},
    "Saturn": {"Sun", "Moon", "Mars"},
    "Rahu": {"Sun", "Moon", "Mars"},
    "Ketu": {"Sun", "Moon"},
}

NATURAL_BENEFICS = {"Jupiter", "Venus", "Moon", "Mercury"}
NATURAL_MALEFICS = {"Sun", "Mars", "Saturn", "Rahu", "Ketu"}

KENDRAS = {1, 4, 7, 10}
TRIKONAS = {1, 5, 9}
DUSTHANAS = {6, 8, 12}

HOUSE_MEANING = {
    1: "self, body, overall direction of life",
    2: "wealth, family, speech",
    3: "courage, siblings, communication, effort",
    4: "home, mother, property, inner peace",
    5: "education, intelligence, children, creativity",
    6: "competition, debts, health, service",
    7: "marriage, partnership, business ties",
    8: "sudden events, longevity, hidden matters",
    9: "fortune, dharma, father, higher learning",
    10: "career, status, public role",
    11: "gains, income, network, fulfilment of desires",
    12: "expenses, foreign lands, moksha, letting go",
}

MAHADASHA_THEME = {
    "Sun": "authority, recognition, dealings with government or seniors, health of self-identity",
    "Moon": "mind, mother, emotional life, travel and public contact",
    "Mars": "energy, property, siblings, disputes and decisive action",
    "Mercury": "learning, trade, communication, analysis and negotiation",
    "Jupiter": "wisdom, teachers, children, growth and ethical expansion",
    "Venus": "relationships, comfort, art, vehicles and material refinement",
    "Saturn": "discipline, delays that teach, long-term structures, hard-earned results",
    "Rahu": "ambition, unconventional routes, foreign links, sudden rise with restlessness",
    "Ketu": "detachment, research, spirituality, cutting away what no longer fits",
}


# ===========================================================================
# Helpers
# ===========================================================================
def _sign_of(planet: dict) -> int:
    """Rashi index 0-11 of a planet record from kundli_service."""
    return RASHIS_EN.index(planet["rashi"])


def _deg_in_sign(planet: dict) -> float:
    return float(planet["longitude"]) % 30.0


def _house_sign(asc_idx: int, house: int) -> int:
    """Whole-sign: which rashi occupies house N."""
    return (asc_idx + house - 1) % 12


def _house_lord(asc_idx: int, house: int) -> str:
    """English planet name that lords house N."""
    return SANSKRIT_TO_EN[RASHI_LORDS[_house_sign(asc_idx, house)]]


def _lordships(asc_idx: int, planet_en: str) -> list[int]:
    """Which houses this planet lords, for this ascendant."""
    sans = EN_TO_SANSKRIT[planet_en]
    return [h for h in range(1, 13) if RASHI_LORDS[_house_sign(asc_idx, h)] == sans]


def _house_distance(from_sign: int, to_sign: int) -> int:
    """1-12 distance counting the starting sign as 1."""
    return ((to_sign - from_sign) % 12) + 1


# ===========================================================================
# 1. Graha bala — dignity + strength
# ===========================================================================
def _dignity(planet_en: str, sign_idx: int, deg: float) -> tuple[str, str, int]:
    """
    Returns (dignity_code, human_label, score_0_100).
    Order matters: exaltation/debilitation outrank moolatrikona and own sign.
    """
    ex_sign, ex_deg = EXALTATION.get(planet_en, (-1, 0))
    db_sign, _ = DEBILITATION.get(planet_en, (-1, 0))

    if sign_idx == ex_sign:
        # Closer to the deep-exaltation degree = stronger
        closeness = max(0.0, 1.0 - abs(deg - ex_deg) / 30.0)
        return "exalted", "Exalted (Uccha)", int(85 + 15 * closeness)
    if sign_idx == db_sign:
        return "debilitated", "Debilitated (Neecha)", 15

    mt = MOOLATRIKONA.get(planet_en)
    if mt and sign_idx == mt[0] and mt[1] <= deg <= mt[2]:
        return "moolatrikona", "Moolatrikona", 90

    if sign_idx in OWN_SIGNS.get(planet_en, []):
        return "own", "Own sign (Swakshetra)", 80

    lord_en = SANSKRIT_TO_EN[RASHI_LORDS[sign_idx]]
    if lord_en == planet_en:
        return "own", "Own sign (Swakshetra)", 80
    if lord_en in FRIENDS.get(planet_en, set()):
        return "friend", "Friend's sign (Mitra)", 65
    if lord_en in ENEMIES.get(planet_en, set()):
        return "enemy", "Enemy's sign (Shatru)", 30
    return "neutral", "Neutral sign (Sama)", 50


def compute_graha_bala(kundli: dict) -> list[dict]:
    asc_idx = RASHIS_EN.index(kundli["lagna"]["rashi"])
    out = []
    for p in kundli["planets"]:
        en = p["name"]
        sign_idx = _sign_of(p)
        deg = _deg_in_sign(p)
        code, label, score = _dignity(en, sign_idx, deg)
        lords = _lordships(asc_idx, en)
        house = p["house"]

        where = f"the {_ordinal(house)} house ({HOUSE_MEANING[house]})"
        if code == "exalted":
            reading = (f"{en} is exalted in {p['rashi']} — it gives its results "
                       f"generously here, and {where} is well supported.")
        elif code == "debilitated":
            reading = (f"{en} is debilitated in {p['rashi']} — it works below its "
                       f"natural capacity, so {where} needs conscious effort.")
        elif code == "moolatrikona":
            reading = (f"{en} sits in its moolatrikona in {p['rashi']} — near its "
                       f"best working strength, which lifts {where}.")
        elif code == "own":
            reading = (f"{en} sits in its own sign {p['rashi']} — comfortable and "
                       f"stable, strengthening {where}.")
        elif code == "friend":
            reading = (f"{en} sits in a friendly sign ({p['rashi']}) — it functions "
                       f"smoothly for {where}.")
        elif code == "enemy":
            reading = (f"{en} sits in an enemy's sign ({p['rashi']}) — results for "
                       f"{where} come with friction.")
        else:
            reading = (f"{en} sits in a neutral sign ({p['rashi']}) — ordinary, "
                       f"workmanlike results for {where}.")

        out.append({
            "planet": en,
            "planet_hi": PLANET_HI.get(en, en),
            "rashi": p["rashi"],
            "rashi_hi": p.get("rashi_hindi", ""),
            "house": house,
            "degree_in_sign": round(deg, 2),
            "dignity": code,
            "dignity_label": label,
            "strength_score": score,
            "lords_houses": lords,
            "nature": ("benefic" if en in NATURAL_BENEFICS else "malefic"),
            "reading": reading,
        })
    return out


# ===========================================================================
# 2. Yogas
# ===========================================================================
_MAHAPURUSHA = {
    "Mars": ("Ruchaka Yoga", "रुचक योग",
             "Commanding presence, physical courage, leadership through action."),
    "Mercury": ("Bhadra Yoga", "भद्र योग",
                "Sharp intellect, persuasive speech, success through learning and trade."),
    "Jupiter": ("Hamsa Yoga", "हंस योग",
                "Wisdom, respect, a principled nature others trust."),
    "Venus": ("Malavya Yoga", "मालव्य योग",
              "Refinement, comfort, attraction, artistic and material grace."),
    "Saturn": ("Sasa Yoga", "शश योग",
               "Authority built slowly, discipline, power over people and systems."),
}


def compute_yogas(kundli: dict, bala: list[dict]) -> list[dict]:
    asc_idx = RASHIS_EN.index(kundli["lagna"]["rashi"])
    planets = {p["name"]: p for p in kundli["planets"]}
    bala_by = {b["planet"]: b for b in bala}
    yogas: list[dict] = []

    def add(name, name_hi, kind, detail, meaning):
        yogas.append({"name": name, "name_hi": name_hi, "type": kind,
                      "detail": detail, "meaning": meaning})

    # --- Panch Mahapurusha: own/exalted AND in a kendra from lagna ---
    for pl, (nm, nm_hi, meaning) in _MAHAPURUSHA.items():
        p = planets.get(pl)
        if not p:
            continue
        if p["house"] in KENDRAS and bala_by[pl]["dignity"] in ("own", "exalted", "moolatrikona"):
            add(nm, nm_hi, "benefic",
                f"{pl} in {p['rashi']} ({bala_by[pl]['dignity_label']}) in kendra "
                f"house {p['house']}.", meaning)

    # --- Gaja Kesari: Jupiter in a kendra counted from the Moon ---
    if "Jupiter" in planets and "Moon" in planets:
        d = _house_distance(_sign_of(planets["Moon"]), _sign_of(planets["Jupiter"]))
        if d in KENDRAS:
            add("Gaja Kesari Yoga", "गजकेसरी योग", "benefic",
                f"Jupiter is {d}th from the Moon (a kendra).",
                "Lasting reputation, sound judgement, support from well-placed people.")

    # --- Budhaditya: Sun and Mercury in the same sign ---
    if "Sun" in planets and "Mercury" in planets:
        if _sign_of(planets["Sun"]) == _sign_of(planets["Mercury"]):
            add("Budhaditya Yoga", "बुधादित्य योग", "benefic",
                f"Sun and Mercury together in {planets['Sun']['rashi']} "
                f"(house {planets['Sun']['house']}).",
                "Clear intelligence, skill with words and analysis, recognition for competence.")

    # --- Chandra-Mangal: Moon with Mars ---
    if "Moon" in planets and "Mars" in planets:
        if _sign_of(planets["Moon"]) == _sign_of(planets["Mars"]):
            add("Chandra-Mangal Yoga", "चंद्र-मंगल योग", "benefic",
                f"Moon and Mars together in {planets['Moon']['rashi']}.",
                "Drive to earn, enterprising mind, money made through initiative.")

    # --- Sunapha / Anapha / Durudhara / Kemadruma (from the Moon) ---
    moon_sign = _sign_of(planets["Moon"]) if "Moon" in planets else None
    if moon_sign is not None:
        second = (moon_sign + 1) % 12
        twelfth = (moon_sign - 1) % 12
        near = [p["name"] for p in kundli["planets"]
                if p["name"] not in ("Sun", "Moon", "Rahu", "Ketu")]
        in2 = [n for n in near if _sign_of(planets[n]) == second]
        in12 = [n for n in near if _sign_of(planets[n]) == twelfth]
        if in2 and in12:
            add("Durudhara Yoga", "दुरुधरा योग", "benefic",
                f"Planets on both sides of the Moon ({', '.join(in12)} | {', '.join(in2)}).",
                "Comfort and means through life; rarely left without support.")
        elif in2:
            add("Sunapha Yoga", "सुनफा योग", "benefic",
                f"{', '.join(in2)} in the 2nd from the Moon.",
                "Self-earned wealth and a settled, self-reliant mind.")
        elif in12:
            add("Anapha Yoga", "अनफा योग", "benefic",
                f"{', '.join(in12)} in the 12th from the Moon.",
                "Health, dignity and a naturally detached, well-regarded nature.")
        else:
            # Kemadruma is cancelled (Kemadruma Bhanga) by any of the classical
            # reliefs. Reporting the dosha without checking these would scare a
            # user over a yoga that does not actually operate.
            bhanga = []
            for n, pp in planets.items():
                if n not in ("Moon", "Rahu", "Ketu") and pp["house"] in KENDRAS:
                    bhanga.append(f"{n} occupies kendra house {pp['house']} from lagna")
                    break
            if "Moon" in planets and planets["Moon"]["house"] in KENDRAS:
                bhanga.append(f"the Moon itself is in kendra house {planets['Moon']['house']}")
            if "Jupiter" in planets:
                dj = _house_distance(moon_sign, _sign_of(planets["Jupiter"]))
                if dj in (1, 5, 7, 9):  # Jupiter's conjunction or full aspects on the Moon
                    bhanga.append(f"Jupiter aspects the Moon (it is {dj}th from it)")

            if bhanga:
                add("Kemadruma Bhanga", "केमद्रुम भंग", "benefic",
                    "Kemadruma forms (no planet in the 2nd or 12th from the Moon) but is "
                    f"cancelled — {'; '.join(bhanga)}.",
                    "The isolation this yoga would bring does not operate. Treated "
                    "classically as cancelled, and in several texts the cancellation "
                    "itself is read as a mark of self-made success.")
            else:
                add("Kemadruma Yoga", "केमद्रुम योग", "malefic",
                    "No planet in the 2nd or 12th from the Moon, and no classical "
                    "cancellation applies.",
                    "Phases of feeling unsupported; steadier once own routines and "
                    "people are deliberately built.")

    # --- Kendra-Trikona Raja Yoga: a kendra lord linked to a trikona lord ---
    kendra_lords = {_house_lord(asc_idx, h) for h in KENDRAS}
    trikona_lords = {_house_lord(asc_idx, h) for h in TRIKONAS}
    for kl in kendra_lords:
        for tl in trikona_lords:
            if kl == tl or kl not in planets or tl not in planets:
                continue
            if _sign_of(planets[kl]) == _sign_of(planets[tl]):
                add("Raja Yoga", "राज योग", "benefic",
                    f"{kl} (kendra lord) and {tl} (trikona lord) conjunct in "
                    f"{planets[kl]['rashi']}, house {planets[kl]['house']}.",
                    "A rise in standing — authority, position and recognition that lasts.")
                break

    # --- Vipreet Raja Yoga: a dusthana lord sitting in a dusthana.
    # Named by which dusthana it lords: 6th -> Harsha, 8th -> Sarala, 12th -> Vimala.
    _VIPREET = {6: ("Harsha Yoga", "हर्ष योग"),
                8: ("Sarala Yoga", "सरल योग"),
                12: ("Vimala Yoga", "विमल योग")}
    lagna_lord = _house_lord(asc_idx, 1)
    for h in DUSTHANAS:
        lord = _house_lord(asc_idx, h)
        p = planets.get(lord)
        if p and p["house"] in DUSTHANAS:
            nm, nm_hi = _VIPREET[h]
            detail = f"{lord}, lord of house {h}, placed in house {p['house']}."
            meaning = "Gains that arrive through difficulty — setbacks turn into advantage."
            # When the same graha also owns the lagna, classical texts give the
            # lagna lordship precedence, so the vipreet effect is muted.
            if lord == lagna_lord:
                detail += (f" Note: {lord} also lords your lagna, so its role as "
                           "Ascendant lord takes precedence.")
                meaning = ("Difficulties convert into advantage, though more mildly here — "
                           "the same graha rules your lagna, and that lordship leads.")
            add(nm, nm_hi, "benefic", detail, meaning)
            break

    # --- Neecha Bhanga: cancellation of debilitation ---
    for b in bala:
        if b["dignity"] != "debilitated":
            continue
        pl = b["planet"]
        p = planets[pl]
        deb_sign = _sign_of(p)
        deb_lord = SANSKRIT_TO_EN[RASHI_LORDS[deb_sign]]
        ex_sign = EXALTATION.get(pl, (-1, 0))[0]
        ex_lord = SANSKRIT_TO_EN[RASHI_LORDS[ex_sign]] if ex_sign >= 0 else None
        reasons = []
        if deb_lord in planets and planets[deb_lord]["house"] in KENDRAS:
            reasons.append(f"its dispositor {deb_lord} sits in a kendra")
        if ex_lord and ex_lord in planets and planets[ex_lord]["house"] in KENDRAS:
            reasons.append(f"{ex_lord} (lord of its exaltation sign) is in a kendra")
        if p["house"] in KENDRAS:
            reasons.append(f"it is itself in kendra house {p['house']}")
        if reasons:
            add("Neecha Bhanga Raja Yoga", "नीचभंग राज योग", "benefic",
                f"{pl} is debilitated in {p['rashi']}, but {'; '.join(reasons)}.",
                f"The weakness of {pl} is largely cancelled — early struggle in these "
                "matters turns into unusual strength later.")

    return yogas


# ===========================================================================
# 3. Doshas
# ===========================================================================
# Manglik houses from lagna — the common North-Indian set.
MANGLIK_HOUSES = {1, 2, 4, 7, 8, 12}


def _current_saturn_sign() -> Optional[int]:
    """Sidereal rashi index Saturn is transiting right now."""
    if not _SWE_OK:
        return None
    try:
        now = datetime.now(timezone.utc)
        jd = swe.julday(now.year, now.month, now.day,
                        now.hour + now.minute / 60.0)
        lon = swe.calc_ut(jd, swe.SATURN, swe.FLG_SWIEPH | swe.FLG_SIDEREAL)[0][0]
        return int(lon // 30) % 12
    except Exception as e:
        logger.warning("Saturn transit calc failed: %s", e)
        return None


def compute_doshas(kundli: dict) -> list[dict]:
    planets = {p["name"]: p for p in kundli["planets"]}
    out: list[dict] = []

    # --- Mangal / Manglik dosha ---
    mars = planets.get("Mars")
    if mars:
        present = mars["house"] in MANGLIK_HOUSES
        out.append({
            "name": "Mangal Dosha (Manglik)",
            "name_hi": "मंगल दोष",
            "present": present,
            "detail": (f"Mars is in house {mars['house']} from the Ascendant."
                       + ("" if present else " This is outside the Manglik houses "
                          "(1, 2, 4, 7, 8, 12).")),
            "reading": (
                "Mars sits in one of the Manglik houses. Classically this asks for care "
                "in marriage matters — matching with a chart of similar standing, and "
                "patience with temper and haste. Its force reduces with age and when "
                "Mars is otherwise strong or well aspected."
                if present else
                "No Mangal Dosha from the Ascendant — Mars is outside houses 1, 2, 4, 7, 8 and 12."
            ),
        })

    # --- Kaal Sarp: all seven grahas on one side of the Rahu-Ketu axis ---
    rahu, ketu = planets.get("Rahu"), planets.get("Ketu")
    if rahu and ketu:
        r = float(rahu["longitude"]) % 360
        others = [float(planets[n]["longitude"]) % 360
                  for n in ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn")
                  if n in planets]
        # Measure each graha's angular distance travelling forward from Rahu.
        arcs = [(x - r) % 360 for x in others]
        present = bool(arcs) and (all(a <= 180 for a in arcs) or all(a >= 180 for a in arcs))
        out.append({
            "name": "Kaal Sarp Dosha",
            "name_hi": "काल सर्प दोष",
            "present": present,
            "detail": ("All seven grahas fall on one side of the Rahu-Ketu axis."
                       if present else
                       "The grahas fall on both sides of the Rahu-Ketu axis, so the "
                       "yoga does not form."),
            "reading": (
                "Effort can feel blocked until a certain age, after which things open up "
                "noticeably. Classically treated as a timing pattern, not a verdict — a "
                "strong lagna lord and a running benefic dasha dilute it a great deal."
                if present else
                "No Kaal Sarp Dosha in this chart."
            ),
        })

    # --- Sade Sati: Saturn transiting 12th / 1st / 2nd from the natal Moon ---
    moon = planets.get("Moon")
    sat_sign = _current_saturn_sign()
    if moon and sat_sign is not None:
        moon_sign = _sign_of(moon)
        d = _house_distance(moon_sign, sat_sign)
        phase_map = {12: "First phase (rising)", 1: "Second phase (peak)", 2: "Third phase (setting)"}
        present = d in (12, 1, 2)
        out.append({
            "name": "Sade Sati",
            "name_hi": "साढ़े साती",
            "present": present,
            "detail": (f"Saturn is currently transiting {RASHIS_EN[sat_sign]}, which is "
                       f"the {d}th from your natal Moon in {RASHIS_EN[moon_sign]}."),
            "phase": phase_map.get(d) if present else None,
            "reading": (
                f"Sade Sati is running — {phase_map.get(d, '')}. This is the seven-and-a-half "
                "year Saturn passage around the Moon. It asks for realism, routine and "
                "patience; what is built carefully during it tends to hold. Not a period of "
                "misfortune so much as one that removes what was never solid."
                if present else
                "Sade Sati is not running at present."
            ),
        })

    return out


# ===========================================================================
# 4. Bhava phala — key life areas via house lords
# ===========================================================================
_AREAS = [
    ("lagna", 1, "Self and life direction", "व्यक्तित्व"),
    ("wealth", 2, "Wealth and family", "धन"),
    ("education", 5, "Education and intelligence", "शिक्षा"),
    ("marriage", 7, "Marriage and partnership", "विवाह"),
    ("fortune", 9, "Fortune and dharma", "भाग्य"),
    ("career", 10, "Career and status", "करियर"),
    ("gains", 11, "Income and gains", "लाभ"),
]

# Grammatical fragment per dignity, so the sentence reads properly.
# ("is own sign (swakshetra) in Makara" was broken English.)
_DIGNITY_PHRASE = {
    "exalted": "is exalted",
    "debilitated": "is debilitated",
    "moolatrikona": "sits in its moolatrikona",
    "own": "sits in its own sign",
    "friend": "sits in a friendly sign",
    "enemy": "sits in an enemy's sign",
    "neutral": "sits in a neutral sign",
}

# Same idea but with the rashi folded in, so a sentence doesn't end up saying
# "sits in an enemy's sign in Mithuna and sits in the 9th house".
_DIGNITY_WITH_SIGN = {
    "exalted": "is exalted in {rashi}",
    "debilitated": "is debilitated in {rashi}",
    "moolatrikona": "occupies its moolatrikona in {rashi}",
    "own": "occupies its own sign {rashi}",
    "friend": "sits in {rashi}, a friendly sign",
    "enemy": "sits in {rashi}, an enemy's sign",
    "neutral": "sits in {rashi}, a neutral sign",
}

# What each verdict actually MEANS for that specific life area. Without this
# every area got the same generic sentence, which read like a copy-paste bug
# whenever one graha lorded two of these houses (e.g. Mars rules both the
# 2nd and 7th for a Tula lagna).
_AREA_OUTCOME = {
    "lagna": {
        "strong": "your constitution, confidence and sense of direction are well backed — you recover quickly and people read you as sure of yourself",
        "mixed": "self-assurance arrives in waves, and your direction clarifies in stages rather than all at once",
        "weak": "identity and direction take their time to settle, and firm up noticeably once you stop measuring yourself against others",
        "ok": "you carry a steady sense of self — neither dramatic nor fragile",
    },
    "wealth": {
        "strong": "savings accumulate, family resources back you up, and your word carries weight in money matters",
        "mixed": "income is real but uneven — wealth builds in bursts, and family finances need periodic sorting",
        "weak": "money is earned the hard way early on, and consolidates properly once spending has structure",
        "ok": "finances stay ordinary but workable — enough, with care",
    },
    "education": {
        "strong": "study comes naturally, you retain what you learn, and formal qualifications land where you want them",
        "mixed": "you have a capable mind that needs the right subject — interest, not ability, is the variable",
        "weak": "formal education runs into obstacles, though self-taught depth often exceeds the certificate",
        "ok": "academic progress stays steady, without either struggle or distinction",
    },
    "marriage": {
        "strong": "partnership suits you — you choose well, and the relationship itself becomes a source of stability",
        "mixed": "partnership brings growth through friction, and compatibility matters more here than chemistry",
        "weak": "marriage asks for patience and usually settles later, with rushing it as the main risk",
        "ok": "married life runs on ordinary terms — effort in, results out",
    },
    "fortune": {
        "strong": "luck tends to meet you halfway, and elders, teachers and timing work in your favour",
        "mixed": "fortune turns up unevenly — the breaks come, but rarely when expected",
        "weak": "little comes by luck, and what you build yourself is what holds",
        "ok": "you get a fair share of fortune, neither charmed nor unlucky",
    },
    "career": {
        "strong": "professional standing rises steadily, and seniors notice your work without you pushing for it",
        "mixed": "career moves in steps — stretches of visible progress separated by plateaus",
        "weak": "professional recognition lags behind actual ability, and arrives later than it should",
        "ok": "working life stays solid, with progress roughly proportional to effort",
    },
    "gains": {
        "strong": "income flows from several directions, and your network reliably turns into opportunity",
        "mixed": "gains are genuine but irregular, and the network matters more than the salary",
        "weak": "returns take longer to arrive than the work deserves, then improve markedly",
        "ok": "gains stay reasonable and dependable",
    },
}

_VERDICT_KEY = {"strong": "strong", "mixed": "mixed",
                "needs effort": "weak", "workable": "ok"}


def _ordinal(n: int) -> str:
    """1 -> 1st, 2 -> 2nd, 3 -> 3rd, 4 -> 4th, 11 -> 11th ..."""
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }".replace(" ", "")


def compute_bhava_phala(kundli: dict, bala: list[dict]) -> list[dict]:
    asc_idx = RASHIS_EN.index(kundli["lagna"]["rashi"])
    planets = {p["name"]: p for p in kundli["planets"]}
    bala_by = {b["planet"]: b for b in bala}
    out = []

    # A graha often rules two of the houses below (Mars rules the 2nd and 7th
    # for a Tula lagna, Venus the 1st and 8th, and so on). Note those pairs so
    # the reading can say the two areas are linked, instead of printing the
    # same sentence twice and looking like a bug.
    lord_to_areas: dict[str, list[str]] = {}
    for key, house, title, _ in _AREAS:
        lord_to_areas.setdefault(_house_lord(asc_idx, house), []).append(title)

    for key, house, title, title_hi in _AREAS:
        lord = _house_lord(asc_idx, house)
        p = planets.get(lord)
        if not p:
            continue
        b = bala_by[lord]
        placed = p["house"]
        quality = b["dignity"]

        if quality in ("exalted", "moolatrikona", "own"):
            verdict = "strong"
        elif quality == "debilitated":
            verdict = "needs effort"
        elif quality == "enemy":
            verdict = "mixed"
        else:
            verdict = "workable"

        # Sentence 1 — the astrological fact, grammatical and with real ordinals.
        fact = (f"{lord}, lord of your {_ordinal(house)} house, "
                f"{_DIGNITY_WITH_SIGN[quality].format(rashi=p['rashi'])}, placed in the "
                f"{_ordinal(placed)} house ({HOUSE_MEANING[placed]}).")

        # Sentence 2 — what that means for THIS area specifically.
        outcome = _AREA_OUTCOME[key][_VERDICT_KEY[verdict]]
        line = f"{fact} In practice, {outcome}."

        # Sentence 3 — placement modifier, phrased per area rather than generically.
        if placed in DUSTHANAS and quality not in ("exalted", "own", "moolatrikona"):
            line += (f" Sitting in the {_ordinal(placed)} adds a testing edge here — "
                     "this part of life gives only after it has asked something of you.")
        elif placed in KENDRAS:
            line += (f" The {_ordinal(placed)} is a kendra, a pillar house, which gives "
                     "this area staying power.")
        elif placed in TRIKONAS:
            line += (f" The {_ordinal(placed)} is a trikona, a house of merit, which "
                     "quietly supports this area.")

        # Sentence 4 — only when the same graha also runs another listed area.
        shared = [t for t in lord_to_areas.get(lord, []) if t != title]
        if shared:
            line += (f" Note that {lord} also rules {' and '.join(shared).lower()}, "
                     f"so these move together in your chart — what lifts one tends "
                     f"to lift the other.")

        out.append({
            "key": key, "house": house, "title": title, "title_hi": title_hi,
            "lord": lord, "lord_hi": PLANET_HI.get(lord, lord),
            "lord_placed_house": placed, "lord_rashi": p["rashi"],
            "lord_dignity": b["dignity_label"], "verdict": verdict,
            "also_rules": shared, "reading": line,
        })
    return out


# ===========================================================================
# 5. Dasha phala — the running Mahadasha read properly
# ===========================================================================
def compute_dasha_phala(kundli: dict, bala: list[dict]) -> Optional[dict]:
    md = kundli.get("mahadasha_current") or {}
    lord_raw = md.get("lord") or md.get("planet") or md.get("name")
    if not lord_raw:
        return None

    # Dasha lord may arrive as Sanskrit ("Shani") or English ("Saturn")
    lord_en = SANSKRIT_TO_EN.get(lord_raw, lord_raw)
    if lord_en not in EN_TO_SANSKRIT:
        return None

    asc_idx = RASHIS_EN.index(kundli["lagna"]["rashi"])
    planets = {p["name"]: p for p in kundli["planets"]}
    p = planets.get(lord_en)
    b = next((x for x in bala if x["planet"] == lord_en), None)
    if not p or not b:
        return None

    lords = _lordships(asc_idx, lord_en)
    theme = MAHADASHA_THEME.get(lord_en, "")
    if lords:
        ords = [_ordinal(h) for h in lords]
        houses_txt = (ords[0] if len(ords) == 1
                      else " and ".join([", ".join(ords[:-1]), ords[-1]]))
        houses_txt = f"the {houses_txt} house" + ("s" if len(ords) > 1 else "")
    else:
        houses_txt = "no house (Rahu and Ketu own none)"

    if b["dignity"] in ("exalted", "own", "moolatrikona"):
        tone = ("This is a supportive period. The dasha lord is strong, so its natural "
                "significations tend to deliver rather than frustrate.")
    elif b["dignity"] == "debilitated":
        tone = ("The dasha lord is weak by sign, so this period rewards patience and "
                "steady work more than bold moves. Results arrive, but later than hoped.")
    elif b["dignity"] == "enemy":
        tone = ("The dasha lord sits uneasily, so the period runs in stops and starts. "
                "Picking fewer priorities helps more than pushing on all fronts.")
    else:
        tone = ("A workmanlike period — neither unusually easy nor unusually hard. "
                "Outcomes follow effort fairly directly.")

    reading = (
        f"You are running the {lord_en} Mahadasha. {lord_en} {_DIGNITY_PHRASE[b['dignity']]} "
        f"in {p['rashi']}, placed in the {_ordinal(p['house'])} house "
        f"({HOUSE_MEANING[p['house']]}). It rules {houses_txt}, so those matters come to "
        f"the front during this period. Themes to expect: {theme}. {tone}"
    )

    return {
        "lord": lord_en,
        "lord_hi": PLANET_HI.get(lord_en, lord_en),
        "period": md,
        "lord_house": p["house"],
        "lord_rashi": p["rashi"],
        "lord_dignity": b["dignity_label"],
        "lords_houses": lords,
        "reading": reading,
    }


# ===========================================================================
# 6. Rashi Maitri — which signs of people suit you, and which grate
# ===========================================================================
# Two classical layers combine here:
#   (a) Lord friendship (naisargika maitri) — the lord of their sign vs the
#       lord of yours, using the same friend/enemy tables as graha bala.
#   (b) Relative position of their sign from yours, the "rashi koota" axis
#       every matchmaker uses: 5-9 is the harmonious one, 6-8 the difficult
#       one, 2-12 the draining one, and so on.
# Both are deterministic. Neither predicts a person's character — they
# describe how two charts sit against each other, which is all the classical
# rule claims.
_AXIS_READING = {
    1:  ("Same sign", "same outlook and the same blind spots — easy to be around, "
                      "less useful when you need a different view"),
    2:  ("Dwirdwadasha (2-12)", "money and energy tend to drain one way; workable "
                                "socially, strained in shared finances"),
    3:  ("Growth axis (3-11)", "they push you to act and you gain through them — "
                               "good for ventures and networks"),
    4:  ("Domestic axis (4-10)", "practical and supportive; they steady your home "
                                 "or your work without much friction"),
    5:  ("Navapancham (5-9)", "the classically best pairing — natural trust, "
                              "mutual benefit, help that arrives without asking"),
    6:  ("Shadashtak (6-8)", "the classically difficult axis — repeated friction, "
                             "misread intentions, and effort that does not convert"),
    7:  ("Opposition (7-7)", "strong pull and real complementarity, but you will "
                             "argue about method; excellent in partnership, tiring daily"),
    8:  ("Shadashtak (6-8)", "the classically difficult axis — repeated friction, "
                             "misread intentions, and effort that does not convert"),
    9:  ("Navapancham (5-9)", "the classically best pairing — natural trust, "
                              "mutual benefit, help that arrives without asking"),
    10: ("Domestic axis (4-10)", "practical and supportive; they steady your home "
                                 "or your work without much friction"),
    11: ("Growth axis (3-11)", "they push you to act and you gain through them — "
                               "good for ventures and networks"),
    12: ("Dwirdwadasha (2-12)", "money and energy tend to drain one way; workable "
                                "socially, strained in shared finances"),
}
_GOOD_AXES = {5, 9, 3, 11, 4, 10}
_HARD_AXES = {6, 8, 12, 2}


def compute_rashi_maitri(kundli: dict) -> dict:
    """How people of each moon sign tend to sit with this native."""
    moon_sign = RASHIS_EN.index(kundli["rashi"]["name"])
    my_lord = SANSKRIT_TO_EN[RASHI_LORDS[moon_sign]]

    rows = []
    for i in range(12):
        their_lord = SANSKRIT_TO_EN[RASHI_LORDS[i]]
        if their_lord == my_lord:
            lord_rel, lord_score = "same lord", 2
        elif their_lord in FRIENDS.get(my_lord, set()):
            lord_rel, lord_score = "friendly lords", 2
        elif their_lord in ENEMIES.get(my_lord, set()):
            lord_rel, lord_score = "opposed lords", 0
        else:
            lord_rel, lord_score = "neutral lords", 1

        axis = _house_distance(moon_sign, i)
        axis_name, axis_note = _AXIS_READING[axis]
        axis_score = 2 if axis in _GOOD_AXES else (0 if axis in _HARD_AXES else 1)

        total = lord_score + axis_score
        if total >= 3:
            verdict, band = "Mitra", "friendly"
        elif total <= 1:
            verdict, band = "Shatru", "difficult"
        else:
            verdict, band = "Sama", "neutral"

        rows.append({
            "rashi": RASHIS_EN[i],
            "rashi_hi": RASHIS_HI[i],
            "lord": their_lord,
            "axis": axis_name,
            "lord_relation": lord_rel,
            "verdict": verdict,
            "band": band,
            "note": axis_note,
        })

    best = [r["rashi"] for r in rows if r["band"] == "friendly"]
    worst = [r["rashi"] for r in rows if r["band"] == "difficult"]
    return {
        "your_rashi": kundli["rashi"]["name"],
        "your_rashi_lord": my_lord,
        "rows": rows,
        "summary": (
            f"Your Moon is in {RASHIS_EN[moon_sign]}, ruled by {my_lord}. Work and "
            f"partnerships tend to go furthest with people of "
            f"{', '.join(best) if best else 'no particular'} rashi, and take more "
            f"patience with {', '.join(worst) if worst else 'none in particular'}. "
            "This is a tendency between charts, not a judgement of anyone."
        ),
    }


# ===========================================================================
# 7. Tara Bala — the nine taras from your janma nakshatra
# ===========================================================================
# Count from your janma nakshatra to theirs, reduce mod 9. Standard muhurta
# and matching rule; completely deterministic.
_TARAS = [
    ("Janma", "जन्म", "mixed", "shared nature, but shared weakness too — handle with care"),
    ("Sampat", "सम्पत्", "good", "brings wealth and ease; good for money matters and asking favours"),
    ("Vipat", "विपत्", "bad", "brings loss and setback; avoid starting anything important together"),
    ("Kshema", "क्षेम", "good", "brings security and gain; dependable for long work"),
    ("Pratyari", "प्रत्यरि", "bad", "brings obstruction; agreements here tend to stall"),
    ("Sadhaka", "साधक", "good", "gets things accomplished — the tara for getting work done"),
    ("Vadha", "वध", "bad", "the harmful tara; the one to be most careful with"),
    ("Mitra", "मित्र", "good", "a true friend's tara; support arrives freely"),
    ("Ati-Mitra", "अति-मित्र", "good", "the best tara — deep trust and lasting benefit"),
]


def compute_tara_bala(kundli: dict) -> dict:
    """Map all 27 nakshatras to their tara relative to the native's janma nakshatra."""
    try:
        from kundli_service import NAKSHATRA_NAMES_EN
    except Exception:
        return {}

    janma = kundli["janma_nakshatra"]["name"]
    try:
        j_idx = NAKSHATRA_NAMES_EN.index(janma)
    except ValueError:
        return {}

    rows = []
    for i, nak in enumerate(NAKSHATRA_NAMES_EN):
        count = ((i - j_idx) % 27) + 1
        tara_idx = (count - 1) % 9
        name, name_hi, quality, note = _TARAS[tara_idx]
        rows.append({
            "nakshatra": nak, "tara": name, "tara_hi": name_hi,
            "quality": quality, "note": note,
        })

    good = [r["nakshatra"] for r in rows if r["quality"] == "good"]
    bad = [r["nakshatra"] for r in rows if r["quality"] == "bad"]
    return {
        "janma_nakshatra": janma,
        "rows": rows,
        "best_nakshatras": good,
        "avoid_nakshatras": bad,
        "summary": (
            f"Counted from your janma nakshatra {janma}, people born under "
            f"{', '.join(good[:6])} and others in the Sampat, Kshema, Sadhaka, Mitra "
            f"and Ati-Mitra taras tend to help your work along. Those under "
            f"{', '.join(bad[:6])} fall in the Vipat, Pratyari and Vadha taras, where "
            "classical texts advise not starting important work jointly. The same "
            "counting is used to pick an auspicious day, by taking the tara of the "
            "nakshatra running that day."
        ),
    }


# ===========================================================================
# 8. Disha — favourable directions
# ===========================================================================
# Two classical layers again:
#   (a) Every graha owns a fixed direction (dik).
#   (b) Dig Bala: a graha gets full directional strength in one specific
#       house and none in the house opposite it.
_PLANET_DIK = {
    "Sun": ("East", "पूर्व"), "Venus": ("South-East", "आग्नेय"),
    "Mars": ("South", "दक्षिण"), "Rahu": ("South-West", "नैऋत्य"),
    "Saturn": ("West", "पश्चिम"), "Moon": ("North-West", "वायव्य"),
    "Mercury": ("North", "उत्तर"), "Jupiter": ("North-East", "ईशान"),
    "Ketu": ("South-West", "नैऋत्य"),
}
# House where each graha gets full dig bala
_DIG_BALA_HOUSE = {
    "Jupiter": 1, "Mercury": 1,   # East / lagna
    "Moon": 4, "Venus": 4,        # North / fourth
    "Saturn": 7,                  # West / seventh
    "Sun": 10, "Mars": 10,        # South / tenth
}


def compute_disha(kundli: dict, bala: list[dict]) -> dict:
    """Directions that classically favour this chart, and the ones that don't."""
    bala_by = {b["planet"]: b for b in bala}
    planets = {p["name"]: p for p in kundli["planets"]}

    rows = []
    for pl, strong_house in _DIG_BALA_HOUSE.items():
        p, b = planets.get(pl), bala_by.get(pl)
        if not p or not b:
            continue
        # Dig bala falls off with angular distance from the strong house and is
        # zero in the house opposite it.
        dist = abs(((p["house"] - strong_house) % 12))
        dist = min(dist, 12 - dist)          # 0..6
        dig = round((6 - dist) / 6 * 100)    # 100 at the strong house, 0 opposite
        direction, direction_hi = _PLANET_DIK[pl]
        rows.append({
            "planet": pl, "planet_hi": PLANET_HI.get(pl, pl),
            "direction": direction, "direction_hi": direction_hi,
            "house": p["house"], "dig_bala": dig,
            "dignity": b["dignity_label"],
            # A direction is only worth recommending if the graha is both well
            # placed for direction AND not crippled by sign.
            "combined": round(dig * 0.6 + b["strength_score"] * 0.4),
        })

    rows.sort(key=lambda r: -r["combined"])
    favourable = [r for r in rows if r["combined"] >= 60]
    weak = [r for r in rows if r["combined"] < 40]

    if favourable:
        fav_txt = ", ".join(f"{r['direction']} ({r['planet']})" for r in favourable[:3])
        head = (f"Classically your supportive directions are {fav_txt}. "
                "Face these when starting something that matters, and prefer them "
                "for travel, an office desk or a shop entrance.")
    else:
        head = ("No direction stands out strongly in this chart, which classically "
                "means direction matters less for you than timing does.")
    if weak:
        head += (" Least supported: "
                 + ", ".join(f"{r['direction']} ({r['planet']})" for r in weak[:2]) + ".")

    return {"rows": rows, "favourable": [r["direction"] for r in favourable],
            "summary": head}


# ===========================================================================
# 9. Karma yoga — the kind of work the chart is built for
# ===========================================================================
# Derived from the 10th house (karma bhava): its sign, its lord's placement
# and dignity, anything sitting in it, plus the karakatva (natural
# significations) of the strongest graha. This is the standard Parashari
# route to profession, minus the divisional charts.
_KARAKATVA = {
    "Sun": ["government and public office", "administration and leadership",
            "medicine", "anything where your name is on the result"],
    "Moon": ["public-facing work", "food, liquids and hospitality",
             "care, nursing and counselling", "travel and trade that moves"],
    "Mars": ["engineering and technical trades", "land, property and construction",
             "surgery, defence, police", "sport and anything competitive"],
    "Mercury": ["trade and brokerage", "writing, teaching, communication",
                "accounts, analysis and software", "anything needing quick judgement"],
    "Jupiter": ["teaching and advisory work", "law, finance and consulting",
                "religion and philanthropy", "roles where people seek your opinion"],
    "Venus": ["design, art and aesthetics", "clothing, jewellery and luxury goods",
              "entertainment and beauty", "work involving comfort and taste"],
    "Saturn": ["long-horizon and structural work", "labour, mining, iron, machinery",
               "service, administration and systems", "anything rewarding persistence"],
    "Rahu": ["foreign links and import-export", "technology and unconventional routes",
             "media, speculation and scale", "fields with no fixed rulebook"],
    "Ketu": ["research and investigation", "spiritual and healing work",
             "specialised niches", "work done away from the crowd"],
}
_SIGN_MODE = {
    0: "movable", 3: "movable", 6: "movable", 9: "movable",
    1: "fixed", 4: "fixed", 7: "fixed", 10: "fixed",
    2: "dual", 5: "dual", 8: "dual", 11: "dual",
}
_MODE_NOTE = {
    "movable": "work that keeps moving — travel, new ventures, changing settings",
    "fixed": "work that rewards staying put — one role, one trade, built up over years",
    "dual": "work with two threads — a mix of roles, or a main job plus something on the side",
}


def compute_karma_yoga(kundli: dict, bala: list[dict]) -> dict:
    """What kind of work this chart is classically suited to."""
    asc_idx = RASHIS_EN.index(kundli["lagna"]["rashi"])
    planets = {p["name"]: p for p in kundli["planets"]}
    bala_by = {b["planet"]: b for b in bala}

    tenth_sign = _house_sign(asc_idx, 10)
    tenth_lord = SANSKRIT_TO_EN[RASHI_LORDS[tenth_sign]]
    occupants = [p["name"] for p in kundli["planets"] if p["house"] == 10]
    strongest = max(bala, key=lambda b: b["strength_score"])["planet"]
    mode = _SIGN_MODE[tenth_sign]

    # Significators worth listening to, strongest first: anything in the 10th,
    # then the 10th lord, then the chart's strongest graha.
    sources: list[str] = []
    for pl in occupants + [tenth_lord, strongest]:
        if pl in _KARAKATVA and pl not in sources:
            sources.append(pl)

    fields: list[str] = []
    for pl in sources[:3]:
        for f in _KARAKATVA[pl]:
            if f not in fields:
                fields.append(f)

    lord_p = planets.get(tenth_lord)
    lord_b = bala_by.get(tenth_lord)
    where = (f"Its lord {tenth_lord} "
             f"{_DIGNITY_WITH_SIGN[lord_b['dignity']].format(rashi=lord_p['rashi'])}, "
             f"placed in the {_ordinal(lord_p['house'])} house."
             if lord_p and lord_b else "")

    def _join(items: list[str]) -> str:
        if len(items) <= 1:
            return items[0] if items else ""
        return " and ".join([", ".join(items[:-1]), items[-1]])

    summary = (
        f"Your karma bhava (10th house) is {RASHIS_EN[tenth_sign]}, a {mode} sign, "
        f"which favours {_MODE_NOTE[mode]}. {where} "
        + (f"{_join(occupants)} sitting in the 10th adds its own colour to the work. "
           if occupants else "")
        + f"Reading the significations of {_join(sources[:3])}, the fields this "
          "chart is classically built for are listed below. Treat them as the grain "
          "of the wood — work that goes with it meets less resistance than work that "
          "goes across it."
    )

    return {
        "tenth_sign": RASHIS_EN[tenth_sign],
        "tenth_sign_hi": RASHIS_HI[tenth_sign],
        "mode": mode,
        "tenth_lord": tenth_lord,
        "occupants": occupants,
        "significators": sources[:3],
        "fields": fields[:9],
        "summary": summary,
    }


# ===========================================================================
# Entry point
# ===========================================================================
def compute_phaladesh(kundli: dict) -> dict:
    """
    Full classical reading for a chart produced by kundli_service.compute_kundli.
    Pure computation — safe to call without any API key.
    """
    bala = compute_graha_bala(kundli)
    yogas = compute_yogas(kundli, bala)
    doshas = compute_doshas(kundli)
    bhava = compute_bhava_phala(kundli, bala)
    dasha = compute_dasha_phala(kundli, bala)
    maitri = compute_rashi_maitri(kundli)
    tara = compute_tara_bala(kundli)
    disha = compute_disha(kundli, bala)
    karma = compute_karma_yoga(kundli, bala)

    strongest = max(bala, key=lambda b: b["strength_score"])
    weakest = min(bala, key=lambda b: b["strength_score"])
    benefic_yogas = [y for y in yogas if y["type"] == "benefic"]
    active_doshas = [d for d in doshas if d["present"]]

    summary = (
        f"Lagna is {kundli['lagna']['rashi']} with {kundli['lagna']['rashi_lord']} as "
        f"its lord; the Moon is in {kundli['rashi']['name']}, "
        f"{kundli['janma_nakshatra']['name']} nakshatra. "
        f"The strongest graha in this chart is {strongest['planet']}, which "
        f"{_DIGNITY_PHRASE[strongest['dignity']]} in the {_ordinal(strongest['house'])} "
        f"house; the one needing most support is {weakest['planet']}, which "
        f"{_DIGNITY_PHRASE[weakest['dignity']]} in the {_ordinal(weakest['house'])} house. "
        + ((f"{len(benefic_yogas)} favourable yoga"
            f"{'s are' if len(benefic_yogas) != 1 else ' is'} present: "
            + ", ".join(y["name"] for y in benefic_yogas) + ". ")
           if benefic_yogas else "No major classical raja yoga is formed. ")
        + (f"Active doshas: {', '.join(d['name'] for d in active_doshas)}."
           if active_doshas else "No major dosha is active.")
    )

    return {
        "summary": summary,
        "graha_bala": bala,
        "yogas": yogas,
        "doshas": doshas,
        "bhava_phala": bhava,
        "dasha_phala": dasha,
        "rashi_maitri": maitri,
        "tara_bala": tara,
        "disha": disha,
        "karma_yoga": karma,
        "method": ("Classical Parashari rules — dignity tables, yoga definitions, "
                   "dosha conditions, whole-sign house lordships, rashi maitri, "
                   "tara bala, dig bala and graha karakatva. Computed, not generated."),
    }
