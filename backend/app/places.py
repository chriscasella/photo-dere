"""Places on the map: an offline search over towns, states and countries, and
the map's own shapes. Everything comes from files bundled with the app
(see scripts/build_geodata.py); nothing is looked up on the internet."""

from __future__ import annotations

import math
import sqlite3
import threading
import unicodedata
from pathlib import Path
from typing import Any

from .paths import geodata_dir

PRECISIONS = ("exact", "town", "region")
LAYERS = ("land", "borders", "states", "lakes", "rivers", "roads", "urban")
CREDIT = "Map data: Natural Earth, GeoNames"

_local = threading.local()


class PlaceError(ValueError):
    pass


def _db() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        path = geodata_dir() / "places.sqlite"
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro&immutable=1", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _local.conn = conn
    return conn


def available() -> bool:
    return (geodata_dir() / "places.sqlite").is_file()


def key(text: str) -> str:
    """Search form of a name: lower case, no accents, single spaces."""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.lower().replace("’", "'").split())


_KIND_BONUS = {"country": 2.5, "region": 2.0, "town": 0.0}


def _label(r: sqlite3.Row) -> str:
    parts = [r["name"]] + [p for p in (r["region"], r["country"]) if p and p != r["name"]]
    return ", ".join(parts)


def _as_dict(r: sqlite3.Row) -> dict[str, Any]:
    out = {
        "id": r["id"],
        "name": r["name"],
        "label": _label(r),
        "region": r["region"],
        "country": r["country"],
        "kind": r["kind"],
        "lat": r["lat"],
        "lon": r["lon"],
        "precision": "region" if r["kind"] != "town" else "town",
    }
    if r["west"] is not None:
        out["bbox"] = [r["west"], r["south"], r["east"], r["north"]]
    return out


def search(text: str, limit: int = 8) -> list[dict[str, Any]]:
    """Places whose name starts with what was typed, most likely first.
    "Lakewood, Ohio" narrows the towns to that state or country."""
    first, _, rest = text.partition(",")
    q = key(first)
    if len(q) < 2 or not available():
        return []
    narrow = [key(w) for w in rest.split(",") if key(w)]
    rows = _db().execute(
        "SELECT * FROM places WHERE (k >= ? AND k < ?) OR (k2 >= ? AND k2 < ?) "
        "ORDER BY population DESC LIMIT 3000",
        (q, q + "￿", q, q + "￿"),
    ).fetchall()

    def fits(r: sqlite3.Row) -> bool:
        where = (key(r["region"]), key(r["country"]))
        return all(any(w.startswith(n) for w in where) for n in narrow)

    def score(r: sqlite3.Row) -> float:
        exact = 3.0 if q in (r["k"], r["k2"]) else 0.0
        return exact + _KIND_BONUS[r["kind"]] + math.log10(r["population"] + 10) / 2

    ranked = sorted((r for r in rows if fits(r)), key=score, reverse=True)
    seen: set[str] = set()
    out = []
    for r in ranked:
        label = _label(r)
        if label in seen:  # e.g. two GeoNames entries for one town
            continue
        seen.add(label)
        out.append(_as_dict(r))
        if len(out) >= limit:
            break
    return out


def labels(west: float, south: float, east: float, north: float, zoom: int, limit: int = 80) -> list[dict[str, Any]]:
    """Town names to print on the map: the biggest ones in view, more as you zoom in."""
    if not available():
        return []
    min_pop = 2_000_000 if zoom <= 3 else 500_000 if zoom <= 5 else 100_000 if zoom <= 6 else 25_000 if zoom <= 8 else 5_000 if zoom <= 10 else 0
    lon_clause = "lon BETWEEN ? AND ?" if west <= east else "(lon >= ? OR lon <= ?)"
    rows = _db().execute(
        f"SELECT name, lat, lon, population FROM places WHERE kind = 'town' AND population >= ? "
        f"AND lat BETWEEN ? AND ? AND {lon_clause} ORDER BY population DESC LIMIT ?",
        (min_pop, south, north, west, east, limit),
    ).fetchall()
    return [{"name": r["name"], "lat": r["lat"], "lon": r["lon"], "population": r["population"]} for r in rows]


def towns(min_pop: int, near: list[tuple[float, float]] = (), radius: float = 0.3,
          near_min_pop: int = 500) -> list[tuple[str, float, float, int]]:
    """Town names for a map that can't ask for them (the family website): every
    town of at least min_pop people, and smaller ones around the given spots.
    Biggest first."""
    if not available():
        return []
    db = _db()
    rows = {(r["name"], r["lat"], r["lon"]): r["population"] for r in db.execute(
        "SELECT name, lat, lon, population FROM places WHERE kind = 'town' AND population >= ?", (min_pop,))}
    for lat, lon in sorted(set(near)):
        for r in db.execute(
            "SELECT name, lat, lon, population FROM places WHERE kind = 'town' AND population >= ? "
            "AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
            (near_min_pop, lat - radius, lat + radius, lon - radius, lon + radius),
        ):
            rows[(r["name"], r["lat"], r["lon"])] = r["population"]
    return sorted(((n, round(la, 3), round(lo, 3), pop) for (n, la, lo), pop in rows.items()),
                  key=lambda t: (-t[3], t[0], t[1], t[2]))


def layer_path(name: str) -> Path | None:
    if name not in LAYERS:
        return None
    path = geodata_dir() / "layers" / f"{name}.json.gz"
    return path if path.is_file() else None


def clean_place(value: Any) -> dict[str, Any] | None:
    """Validate a place on the map: {lat, lon, precision} or nothing."""
    if value in (None, "", {}):
        return None
    if not isinstance(value, dict):
        raise PlaceError("A place on the map needs a latitude and longitude.")
    try:
        lat, lon = float(value["lat"]), float(value["lon"])
    except (KeyError, TypeError, ValueError):
        raise PlaceError("A place on the map needs a latitude and longitude.") from None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or math.isnan(lat) or math.isnan(lon):
        raise PlaceError("That isn't a real spot on the map.")
    precision = value.get("precision") or "town"
    if precision not in PRECISIONS:
        raise PlaceError("Choose how exact the place is: exact spot, town or region.")
    return {"lat": round(lat, 5), "lon": round(lon, 5), "precision": precision}
