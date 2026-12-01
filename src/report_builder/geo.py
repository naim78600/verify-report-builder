"""In / Out decision from latitude / longitude (with address-text fallback).

"In"  = inside ONE of two city areas: Dhaka City Corporation (DNCC + DSCC) or Chattogram City Corporation.
"Out" = anywhere else (Gazipur, Narayanganj, Savar, Tongi ... are all Out).

Every answer carries a `sure` flag. When the point is close to the edge of the In-area (within
NEAR_KM) or the coordinates disagree / are missing, `sure` is False and the internal report shows the
cell light-blue so a person checks it.

The outlines are approximations drawn from public maps (city-corporation areas). If the bank's own
In/Out list shows a different edge, edit the polygons below (lat, lon pairs, in order) or use the
file  ~/.verify_report_builder/areas.json  ({"Dhaka": [[lat, lon], ...], ...}) - it replaces the built-in outline.
"""
from __future__ import annotations

import json
import math
import re

from . import config

# (lat, lon) outlines
DHAKA_POLYGON = [
    (23.898, 90.372), (23.893, 90.405), (23.872, 90.440), (23.835, 90.465),
    (23.800, 90.462), (23.765, 90.480), (23.745, 90.508), (23.715, 90.518),
    (23.695, 90.512), (23.688, 90.470), (23.688, 90.430), (23.698, 90.395), (23.712, 90.368),
    (23.740, 90.338), (23.790, 90.333), (23.840, 90.333), (23.875, 90.348),
]
# Chattogram City Corporation: Patenga - Halishahar - Agrabad - Kotwali - Bakalia - Chandgaon - Pahartali - Khulshi (approx.)
CHATTOGRAM_POLYGON = [
    (22.225, 91.772), (22.232, 91.812), (22.268, 91.830), (22.305, 91.838), (22.335, 91.848),
    (22.355, 91.878), (22.392, 91.892), (22.425, 91.875), (22.435, 91.822), (22.432, 91.790),
    (22.402, 91.768), (22.350, 91.758), (22.295, 91.758), (22.250, 91.762),
]
AREAS = {"Dhaka": DHAKA_POLYGON, "Chattogram": CHATTOGRAM_POLYGON}


def _load_user_areas() -> dict:
    try:
        raw = json.loads((config.SETTINGS_DIR / "areas.json").read_text(encoding="utf-8"))
        out = {}
        for name, pts in raw.items():
            poly = [(float(a), float(b)) for a, b in pts]
            if len(poly) >= 3:
                out[str(name)] = poly
        return out
    except Exception:
        return {}


NEAR_KM = 2.0           # closer to the edge than this = "not sure"
BD_BOX = (20.5, 26.8, 88.0, 92.8)   # lat_min, lat_max, lon_min, lon_max (valid Bangladesh coordinates)

_IN_WORDS = (
    "gulshan", "banani", "baridhara", "uttara", "mirpur", "mohammadpur", "dhanmondi", "motijheel",
    "farmgate", "tejgaon", "badda", "rampura", "khilgaon", "malibagh", "mogbazar", "shantinagar", "paltan",
    "bashundhara", "khilkhet", "mohakhali", "kawran", "kafrul", "pallabi", "shyamoli", "adabor", "kalabagan",
    "lalmatia", "jatrabari", "demra", "sabujbagh", "shahbagh", "azimpur", "lalbagh", "hazaribagh", "wari",
    "old dhaka", "sutrapur", "gendaria", "tikatuly", "ramna", "segunbagicha", "bangshal", "newmarket",
    "elephant road", "kamalapur", "mugda", "basabo", "shahjahanpur", "banasree", "aftabnagar", "nikunja",
    "cantonment", "airport", "turag", "dakshinkhan", "uttarkhan", "vatara", "satarkul", "tejkunipara",
    # Chattogram City Corporation
    "agrabad", "pahartali", "khulshi", "kulshi", "halishahar", "patenga", "panchlaish", "chandgaon", "bakalia",
    "kotwali", "double mooring", "nasirabad", "muradpur", "bayazid", "bahaddarhat", "sadarghat", "chawkbazar",
    "andarkilla", "firingi bazar", "jamal khan", "lalkhan bazar", "oxygen", "akbarshah", "baluchara",
)
_OUT_WORDS = (
    "gazipur", "narayanganj", "savar", "ashulia", "keraniganj", "narsingdi", "munshiganj", "manikganj",
    "joydebpur", "joydevpur", "board bazar", "konabari", "siddhirganj", "fatullah", "chashara", "tongi", "sitakunda",
    "hathazari", "raozan", "anwara", "sylhet", "rajshahi", "khulna", "barishal", "barisal", "rangpur", "mymensingh",
    "comilla", "cumilla", "bogura", "bogra", "jessore", "jashore", "cox", "dinajpur", "tangail", "faridpur",
    "kishoreganj", "narail", "pabna", "kushtia", "noakhali", "feni", "brahmanbaria", "habiganj", "gopalganj",
    "madaripur", "shariatpur", "jamalpur", "netrokona", "sherpur", "tarakandi", "purbachal", "rupganj",
    "sonargaon", "kaliakoir", "dhamrai", "nabinagar", "araihazar", "sreepur", "kapasia",
)


def valid_coord(lat, lon) -> bool:
    if lat is None or lon is None:
        return False
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return BD_BOX[0] <= lat <= BD_BOX[1] and BD_BOX[2] <= lon <= BD_BOX[3]


def _xy(lat: float, lon: float, lat0: float = 23.78):
    """Local flat km coordinates (good enough for a ~40 km area)."""
    return (lon * 111.32 * math.cos(math.radians(lat0)), lat * 110.57)


def _inside(px, py, poly) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _dist_seg(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    if dx == dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _in_any(lat: float, lon: float, polys) -> str | None:
    px, py = _xy(lat, lon)
    for name, poly in polys:
        if _inside(px, py, poly):
            return name
    return None


def classify_point(lat: float, lon: float) -> tuple[str, bool, str]:
    """-> ("In"/"Out", sure, city name or "").

    A point is "sure" only if eight points on a NEAR_KM circle around it fall on the same side, so the
    shared border between two neighbouring In-cities does not cause a false doubt.
    """
    areas = dict(AREAS)
    areas.update(_load_user_areas())
    polys = [(n, [_xy(a, o) for a, o in p]) for n, p in areas.items()]
    here = _in_any(lat, lon, polys)
    dlat = NEAR_KM / 110.57
    dlon = NEAR_KM / (111.32 * math.cos(math.radians(lat)))
    same = True
    for k in range(8):
        ang = math.radians(45 * k)
        other = _in_any(lat + dlat * math.sin(ang), lon + dlon * math.cos(ang), polys)
        if (other is None) != (here is None):
            same = False
            break
    return ("In" if here else "Out"), same, here or ""


def _word_hit(text: str, words) -> bool:
    return any(re.search(r"\b" + re.escape(w) + r"\b", text) for w in words)


def classify_text(*texts: str) -> str | None:
    """Address words -> "In"/"Out"/None (only a hint, always unsure)."""
    t = " ".join(x for x in texts if x).lower()
    if not t.strip():
        return None
    out, inn = _word_hit(t, _OUT_WORDS), _word_hit(t, _IN_WORDS)
    if out and not inn:
        return "Out"
    if inn and not out:
        return "In"
    return None


# ==============================================================================================================
# ◆ DASHBOARD-MATCH LOGIC: Area In / Out  (v20.1, Naim 01-12-2026)
#   In = inside Dhaka North / Dhaka South City Corporation or Chattogram City Corporation; everything else is Out.
#   The ADDRESS PIN decides (not the visit GPS).  The map address of the pin (exact_address: "..., <area>, <city>") names the
#   city corporation area exactly, so it decides first; the pin's coordinates decide only when the map address names no place.
#   No "near the border" answers: a trip is In or Out.  Only a trip with no map address whose pin is close to the outline is
#   marked for the user to answer (sure = False) - it never prints on the bank's bill.
# ==============================================================================================================
_IN_CITY = {"dhaka", "dhaka city", "dhaka north", "dhaka south", "chattogram", "chattagram", "chittagong", "ctg",
            # Chattogram City Corporation thanas the map writes as the last part
            "halishahar", "pahartali", "panchlaish", "patenga", "bayazid", "bayezid", "bayejid", "chandgaon", "double mooring",
            "doublemooring", "bakalia", "khulshi", "akbarshah", "akbar shah", "epz", "bandar", "chawkbazar", "kotwali chattogram"}
_OUT_AREA = ("savar", "ashulia", "keraniganj", "gazipur", "tongi", "narayanganj", "siddhirganj", "fatullah", "rupganj", "purbachal",
             "sonargaon", "dhamrai", "nawabganj", "dohar", "hathazari", "patiya", "sitakunda", "raozan", "boalkhali", "anwara",
             "karnaphuli", "mirsharai", "fatikchhari", "banshkhali", "chandanaish", "satkania", "rangunia", "sandwip", "munshiganj",
             "manikganj", "narsingdi", "kaliganj", "kaliakoir", "sreepur")


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", (t or "").lower())).strip()


def map_address_area(exact_address: str) -> str | None:
    """'Road 3, Katalganj, Panchlaish, Chattogram' -> In;  'Washpur, Keraniganj' -> Out;  no place named -> None."""
    raw = [p.strip() for p in (exact_address or "").split(",") if _norm(p)]
    parts = [_norm(p) for p in raw]
    if not parts:
        return None
    if re.search(r"\d", raw[-1]) or re.search(r"\b(road|rd|lane|house|flat|block|sector|avenue|street|level|floor)\b", parts[-1]):
        return None                  # the last part is not a place (a typed street address) - the pin's coordinates decide
    city = re.sub(r" (sadar|paurashava|pourashava|city corporation|upazila|thana)$", "", parts[-1]).strip()
    area = parts[-2] if len(parts) > 1 else ""
    if city in _IN_CITY:
        return "Out" if any(re.search(r"\b" + w + r"\b", area) for w in _OUT_AREA) else "In"
    if not re.search(r"[a-z]{3}", city):
        return None
    return "Out"                     # any other city / upazila / district (Savar, Keraniganj, Gazipur, Jaldhaka, Noakhali ...)


_DHAKA_CITY = {"dhaka", "dhaka city", "dhaka north", "dhaka south"}


def trip_city(trip: dict) -> str:
    """Which In-city a trip is in: "Dhaka" / "Chattogram" ("" when it is Out or not known)."""
    raw = [p for p in (trip.get("exact_address") or "").split(",") if _norm(p)]
    if raw and map_address_area(trip.get("exact_address", "")) == "In":
        return "Dhaka" if _norm(raw[-1]) in _DHAKA_CITY else "Chattogram"
    lat, lon = trip.get("lat"), trip.get("lon")
    if not valid_coord(lat, lon):
        lat, lon = trip.get("end_lat"), trip.get("end_lon")
    if valid_coord(lat, lon):
        area, _sure, city = classify_point(float(lat), float(lon))
        return city if area == "In" else ""
    return ""


def trip_area(trip: dict) -> tuple[str, bool, str]:
    """Decide In/Out for one trip -> (area, sure, why).  why is plain English (it never goes on the bank's bill)."""
    # Naim 01-12-2026: Hathazari is Out - a few of its places fall inside the city, most do not - whether the map address or the
    # bank's address names it
    # (the road named "Hathazari Road" runs through the city and is not the place)
    if re.search(r"\bhathazari\b(?! (road|rd)\b)", _norm(trip.get("exact_address", "")) + " | " + _norm(trip.get("address", ""))):
        return "Out", True, "Hathazari is counted as Out"
    lat, lon = trip.get("lat"), trip.get("lon")
    has_pin = valid_coord(lat, lon)
    if has_pin:
        by_map = map_address_area(trip.get("exact_address", ""))
        if by_map:
            return by_map, True, "address pin - map address"
        # no map address: a bank address that NAMES an outside place (Keraniganj, Savar, Gazipur ...) makes it Out.  A bank address
        # ending in "Dhaka" proves nothing (Savar is in Dhaka district), so an In answer is left to the pin's coordinates.
        if classify_text(trip.get("address", "")) == "Out":
            return "Out", True, "address pin - bank address names an outside place"
        area, sure, city = classify_point(float(lat), float(lon))
        return area, sure, "address pin" + (" - " + city if city else "") + ("" if sure else " (no map address, close to the outline)")
    if valid_coord(trip.get("end_lat"), trip.get("end_lon")):            # no address pin: where the verifier was
        area, sure, city = classify_point(float(trip["end_lat"]), float(trip["end_lon"]))
        return area, sure, "visit location (no address pin)"
    hint = classify_text(trip.get("exact_address", ""), trip.get("address", ""), trip.get("area", ""), trip.get("place_name", ""))
    if hint:
        return hint, False, "address text only (no location)"
    return "In", False, "no location and no address"
