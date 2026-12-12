"""Build the offline map and place-name data that ships inside the app.

    python scripts/build_geodata.py

Downloads public map data once into build/geodata-src/ and writes the small,
processed files the app uses into backend/app/geodata/ (committed to git, so
normal builds need no internet):

- places.sqlite  towns and cities (GeoNames cities1000), states/provinces and
                 countries (Natural Earth) for the place search
- layers/*.json.gz  simplified map shapes: land, borders, state lines, lakes,
                 rivers, major roads, built-up areas

Sources and licenses:
- Natural Earth (public domain), https://www.naturalearthdata.com, release v5.1.2
- GeoNames (CC BY 4.0), https://www.geonames.org. The credit is shown on the map.

Natural Earth files are pinned by SHA-256. GeoNames publishes one rolling
file, so its hash is printed and recorded in geodata/SOURCES.txt instead.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import sqlite3
import sys
import unicodedata
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "build" / "geodata-src"
OUT = ROOT / "backend" / "app" / "geodata"

NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/"
NE_FILES = {
    # name: sha256 (filled in from the first download; checked on every later run)
    "ne_10m_land.geojson": "1ac90796408bc6ad6911d69448485d3c4dbf2190370080368a09976e1c9f7416",
    "ne_10m_admin_0_countries.geojson": "239eec57ac17f100a11e2536cffc56752c318b50ae765b0918ff7aab4ce8f255",
    "ne_10m_admin_0_boundary_lines_land.geojson": "74d9c16229c095fde65943a9919e337682f044bcebccb120764f38edf3b70f4a",
    "ne_10m_admin_1_states_provinces.geojson": "22d0e3ad85eb3e27f17cabf8ba2d50e554fbc27a87796ff891d958185da62fb5",
    "ne_10m_admin_1_states_provinces_lines.geojson": "1a1f30ccaaf4cc9c4bde34266f0b8cbb955d3a4cf254b756912255f2ec7c75b6",
    "ne_10m_lakes.geojson": "2d036f53dedec578001c5c30c2959ee7d4eebc1306900fa4367c49929ec8f2d9",
    "ne_10m_lakes_north_america.geojson": "76f49d4b698f3529e690136a989713bcd3c028ade150346f4b358de9815cfc43",
    "ne_10m_rivers_lake_centerlines.geojson": "bb854a900ecbd3b408df46d5e16e3e0f974ba55993f9d8b5c26e855273c0905a",
    "ne_10m_rivers_north_america.geojson": "dcd2348655a5f3d0ea7be35024073ab24f09115d2e4efb77e7bc0a33567db682",
    "ne_10m_roads.geojson": "66a0c7b438e92fd124822cc5921cfa11042f48c294ade5e0f03f2c6640fd0248",
    "ne_10m_urban_areas.geojson": "5136ffd816a9b28c0f295e6797b4c03eaa421be80d78b90f542db4a932dd4497",
}
GEONAMES = {
    "cities1000.zip": "https://download.geonames.org/export/dump/cities1000.zip",
    "admin1CodesASCII.txt": "https://download.geonames.org/export/dump/admin1CodesASCII.txt",
    "countryInfo.txt": "https://download.geonames.org/export/dump/countryInfo.txt",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(name: str, url: str, expected: str = "") -> Path:
    SRC.mkdir(parents=True, exist_ok=True)
    dest = SRC / name
    if not dest.exists():
        print(f"Downloading {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "photo-archive-build"})
        with urllib.request.urlopen(req, timeout=120) as r, open(dest.with_suffix(".part"), "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        dest.with_suffix(".part").replace(dest)
    digest = sha256(dest)
    if expected and digest != expected:
        dest.unlink()
        sys.exit(f"{name}: checksum mismatch (got {digest}). Deleted; check the source before retrying.")
    return dest


def key(text: str) -> str:
    """Search form of a name: lower case, no accents, single spaces."""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.lower().replace("’", "'").split())


# --- Shapes --------------------------------------------------------------------------


def rdp(points: np.ndarray, tol: float) -> np.ndarray:
    """Douglas-Peucker line simplification (iterative)."""
    n = len(points)
    if n < 3:
        return points
    keep = np.zeros(n, bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        p, q = points[a], points[b]
        seg = points[a + 1:b]
        d = q - p
        norm = np.hypot(*d)
        if norm == 0:
            dist = np.hypot(*(seg - p).T)
        else:
            dist = np.abs(d[0] * (seg[:, 1] - p[1]) - d[1] * (seg[:, 0] - p[0])) / norm
        i = int(np.argmax(dist))
        if dist[i] > tol:
            m = a + 1 + i
            keep[m] = True
            stack += [(a, m), (m, b)]
    return points[keep]


def simplify_line(coords, tol: float, min_points: int = 2):
    pts = rdp(np.asarray(coords, float)[:, :2], tol)
    if len(pts) < min_points:
        return None
    return np.round(pts, 4).tolist()


def ring_area(pts) -> float:
    a = np.asarray(pts)
    return abs(np.dot(a[:-1, 0], a[1:, 1]) - np.dot(a[1:, 0], a[:-1, 1])) / 2


def simplify_geometry(geom, tol: float):
    t = geom["type"]
    if t == "LineString":
        c = simplify_line(geom["coordinates"], tol)
        return c and {"type": t, "coordinates": c}
    if t == "MultiLineString":
        lines = [c for c in (simplify_line(l, tol) for l in geom["coordinates"]) if c]
        return lines and {"type": t, "coordinates": lines}
    if t in ("Polygon", "MultiPolygon"):
        polys = [geom["coordinates"]] if t == "Polygon" else geom["coordinates"]
        out = []
        for poly in polys:
            rings = []
            for i, ring in enumerate(poly):
                r = simplify_line(ring, tol, 4)
                if r is None or ring_area(r) < (tol * 3) ** 2:
                    if i == 0:
                        break  # outer ring too small: drop the polygon
                    continue
                rings.append(r)
            if rings:
                out.append(rings)
        return out and {"type": "MultiPolygon", "coordinates": out}
    return None


def load(name: str) -> dict:
    return json.loads(fetch(name, NE + name, NE_FILES[name]).read_text(encoding="utf-8"))


def write_layer(name: str, sources: list[str], tol: float, props=lambda p: {}, keep=lambda p: True) -> None:
    features = []
    for src in sources:
        for f in load(src)["features"]:
            p = f.get("properties") or {}
            if not f.get("geometry") or not keep(p):
                continue
            g = simplify_geometry(f["geometry"], tol)
            if g:
                features.append({"type": "Feature", "properties": props(p), "geometry": g})
    data = json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")).encode()
    dest = OUT / "layers" / f"{name}.json.gz"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(gzip.compress(data, 9, mtime=0))
    print(f"  {name}: {len(features):,} shapes, {dest.stat().st_size / 1e6:.1f} MB")


def build_layers() -> None:
    print("Map layers")
    write_layer("land", ["ne_10m_land.geojson"], 0.004)
    write_layer("borders", ["ne_10m_admin_0_boundary_lines_land.geojson"], 0.004)
    write_layer("states", ["ne_10m_admin_1_states_provinces_lines.geojson"], 0.004,
                keep=lambda p: (p.get("ADM0_A3") or p.get("adm0_a3")) is not None)
    write_layer("lakes", ["ne_10m_lakes.geojson", "ne_10m_lakes_north_america.geojson"], 0.003,
                props=lambda p: {"r": p.get("scalerank", 10)})
    write_layer("rivers", ["ne_10m_rivers_lake_centerlines.geojson", "ne_10m_rivers_north_america.geojson"], 0.004,
                props=lambda p: {"r": p.get("scalerank", 10)})
    write_layer("roads", ["ne_10m_roads.geojson"], 0.004,
                props=lambda p: {"r": p.get("scalerank", 10), "m": 1 if p.get("type") == "Major Highway" else 0},
                keep=lambda p: p.get("type") in ("Major Highway", "Secondary Highway") and p.get("continent") != "Antarctica")
    write_layer("urban", ["ne_10m_urban_areas.geojson"], 0.003)


# --- Places ---------------------------------------------------------------------------


def bbox(geom) -> tuple[float, float, float, float]:
    xs, ys = [], []

    def walk(c):
        if isinstance(c[0], (int, float)):
            xs.append(c[0])
            ys.append(c[1])
        else:
            for x in c:
                walk(x)

    walk(geom["coordinates"])
    return min(xs), min(ys), max(xs), max(ys)


def build_places() -> None:
    print("Places")
    countries: dict[str, str] = {}
    for line in fetch("countryInfo.txt", GEONAMES["countryInfo.txt"]).read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            cols = line.split("\t")
            countries[cols[0]] = cols[4]
    admin1: dict[str, str] = {}
    for line in fetch("admin1CodesASCII.txt", GEONAMES["admin1CodesASCII.txt"]).read_text(encoding="utf-8").splitlines():
        cols = line.split("\t")
        if len(cols) >= 2:
            admin1[cols[0]] = cols[1]

    rows = []
    zpath = fetch("cities1000.zip", GEONAMES["cities1000.zip"])
    with zipfile.ZipFile(zpath) as z, z.open("cities1000.txt") as f:
        reader = csv.reader(io.TextIOWrapper(f, encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE)
        for c in reader:
            name, ascii_, lat, lon, cc, a1, pop = c[1], c[2], float(c[4]), float(c[5]), c[8], c[10], int(c[14] or 0)
            rows.append((name, key(name), key(ascii_) if key(ascii_) != key(name) else None,
                         admin1.get(f"{cc}.{a1}", ""), countries.get(cc, cc), "town",
                         round(lat, 5), round(lon, 5), pop, None, None, None, None))

    for f in load("ne_10m_admin_1_states_provinces.geojson")["features"]:
        p = f["properties"]
        name = p.get("name") or p.get("name_en")
        if not name or not f.get("geometry"):
            continue
        w, s, e, n = bbox(f["geometry"])
        lat, lon = p.get("latitude"), p.get("longitude")
        if lat is None or lon is None:
            lat, lon = (s + n) / 2, (w + e) / 2
        rows.append((name, key(name), None, "", p.get("admin") or "", "region", round(lat, 5), round(lon, 5),
                     0, round(w, 4), round(s, 4), round(e, 4), round(n, 4)))

    for f in load("ne_10m_admin_0_countries.geojson")["features"]:
        p = f["properties"]
        name = p.get("NAME") or p.get("ADMIN")
        if not name or not f.get("geometry"):
            continue
        w, s, e, n = bbox(f["geometry"])
        rows.append((name, key(name), None, "", "", "country", round(p.get("LABEL_Y") or (s + n) / 2, 5),
                     round(p.get("LABEL_X") or (w + e) / 2, 5), int(p.get("POP_EST") or 0),
                     round(w, 4), round(s, 4), round(e, 4), round(n, 4)))

    dest = OUT / "places.sqlite"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    conn.executescript("""
        CREATE TABLE places (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, k TEXT NOT NULL, k2 TEXT,
            region TEXT NOT NULL, country TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('town','region','country')),
            lat REAL NOT NULL, lon REAL NOT NULL, population INTEGER NOT NULL,
            west REAL, south REAL, east REAL, north REAL
        );
    """)
    conn.executemany("INSERT INTO places (name, k, k2, region, country, kind, lat, lon, population, "
                     "west, south, east, north) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.executescript("""
        CREATE INDEX idx_places_k ON places(k);
        CREATE INDEX idx_places_k2 ON places(k2) WHERE k2 IS NOT NULL;
        CREATE INDEX idx_places_pos ON places(kind, population DESC, lat, lon);
    """)
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    tmp.replace(dest)
    print(f"  {len(rows):,} places, {dest.stat().st_size / 1e6:.1f} MB")
    (OUT / "SOURCES.txt").write_text(
        "Offline map and place data, built by scripts/build_geodata.py.\n\n"
        "Natural Earth v5.1.2 (public domain), https://www.naturalearthdata.com\n"
        f"GeoNames cities1000, admin1 codes and country info (CC BY 4.0), https://www.geonames.org, "
        f"downloaded {date.today().isoformat()}, cities1000.zip SHA-256 {sha256(zpath)}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    if "--print-hashes" in sys.argv:
        for n in NE_FILES:
            print(f'    "{n}": "{sha256(fetch(n, NE + n))}",')
        sys.exit()
    build_layers()
    build_places()
