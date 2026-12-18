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

        if code == "exalted":
            reading = (f"{en} is exalted in {p['rashi']} — it gives its results "
                       f"generously here. Matters of house {house} "
                       f"({HOUSE_MEANING[house]}) are well supported.")
        elif code == "debilitated":
            reading = (f"{en} is debilitated in {p['rashi']} — it works below its "
                       f"natural capacity, so house {house} "
                       f"({HOUSE_MEANING[house]}) needs conscious effort.")
        elif code in ("own", "moolatrikona"):
            reading = (f"{en} sits in its {label.lower()} — comfortable and stable, "
                       f"strengthening house {house} ({HOUSE_MEANING[house]}).")
        elif code == "friend":
            reading = (f"{en} is in a friendly sign — it functions smoothly for "
                       f"house {house} matters ({HOUSE_MEANING[house]}).")
        elif code == "enemy":
            reading = (f"{en} is in an enemy's sign — results for house {house} "
                       f"({HOUSE_MEANING[house]}) come with friction.")
        else:
            reading = (f"{en} is in a neutral sign — ordinary, workmanlike results "
                       f"for house {house} ({HOUSE_MEANING[house]}).")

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


def compute_bhava_phala(kundli: dict, bala: list[dict]) -> list[dict]:
    asc_idx = RASHIS_EN.index(kundli["lagna"]["rashi"])
    planets = {p["name"]: p for p in kundli["planets"]}
    bala_by = {b["planet"]: b for b in bala}
    out = []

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
            line = (f"{lord}, lord of your {house}th house, is {b['dignity_label'].lower()} "
                    f"in {p['rashi']} and sits in house {placed}. This area is well "
                    f"supported — results come without having to force them.")
        elif quality == "debilitated":
            verdict = "needs effort"
            line = (f"{lord}, lord of your {house}th house, is debilitated in {p['rashi']} "
                    f"(house {placed}). This area improves markedly with deliberate effort "
                    f"and usually matures later rather than early.")
        elif quality == "enemy":
            verdict = "mixed"
            line = (f"{lord}, lord of your {house}th house, is in an enemy's sign in "
                    f"{p['rashi']} (house {placed}) — progress here comes in steps, with "
                    f"friction along the way.")
        else:
            verdict = "workable"
            line = (f"{lord}, lord of your {house}th house, sits in {p['rashi']} "
                    f"(house {placed}) in a {b['dignity_label'].lower()}. Ordinary, "
                    f"steady results in this area.")

        if placed in DUSTHANAS and quality not in ("exalted", "own", "moolatrikona"):
            line += (f" Placement in house {placed} adds a testing edge — it asks for "
                     "patience before it gives.")
        elif placed in KENDRAS or placed in TRIKONAS:
            line += (f" Placement in house {placed} (a strong house) lifts this further.")

        out.append({
            "key": key, "house": house, "title": title, "title_hi": title_hi,
            "lord": lord, "lord_hi": PLANET_HI.get(lord, lord),
            "lord_placed_house": placed, "lord_rashi": p["rashi"],
            "lord_dignity": b["dignity_label"], "verdict": verdict, "reading": line,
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
    houses_txt = ", ".join(str(h) for h in lords) if lords else "—"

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
        f"You are running the {lord_en} Mahadasha. {lord_en} is placed in {p['rashi']} "
        f"in house {p['house']} ({HOUSE_MEANING[p['house']]}) and is "
        f"{b['dignity_label'].lower()}. It lords house(s) {houses_txt}, so those matters "
        f"come to the front during this period. Themes to expect: {theme}. {tone}"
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

    strongest = max(bala, key=lambda b: b["strength_score"])
    weakest = min(bala, key=lambda b: b["strength_score"])
    benefic_yogas = [y for y in yogas if y["type"] == "benefic"]
    active_doshas = [d for d in doshas if d["present"]]

    summary = (
        f"Lagna is {kundli['lagna']['rashi']} with {kundli['lagna']['rashi_lord']} as "
        f"its lord; the Moon is in {kundli['rashi']['name']}, "
        f"{kundli['janma_nakshatra']['name']} nakshatra. "
        f"The strongest graha in this chart is {strongest['planet']} "
        f"({strongest['dignity_label'].lower()}, house {strongest['house']}), and the one "
        f"needing most support is {weakest['planet']} "
        f"({weakest['dignity_label'].lower()}, house {weakest['house']}). "
        + (f"{len(benefic_yogas)} favourable yoga(s) are present"
           f"{': ' + ', '.join(y['name'] for y in benefic_yogas) if benefic_yogas else ''}. "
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
        "method": ("Classical Parashari rules — dignity tables, yoga definitions, "
                   "dosha conditions and whole-sign house lordships. Computed, not generated."),
    }
