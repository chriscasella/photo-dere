"""Suggesting where photos were taken, from the places already filled in.

A place is a name written on photos ("Grandma's house", "Lakewood, Ohio"),
with or without a spot on the map. For a photo with no place yet, these hints
point at a place already used on other photos:

* copy:   it's another scan or copy of a photo that has the place
* day:    it was taken the same day as photos that have the place
* folder: it came from the same folder as photos that (nearly) all have the place
* look:   it looks like photos taken there (needs the Places pack)

Each is a hint, never proof: suggestions are only ever applied when a person
confirms them, and "not here" is remembered. Photos that share hints but
match no named place are grouped, so a whole group can be named at once.

The look_at_places job reads each photo's thumbnail once to make the copy hint
(a difference hash, which needs no download) and, with the Places pack, what
the photo looks like."""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image

from . import imaging, jobs, metadata, places
from .ai import scenes
from .archive import Archive
from .jobs import JobContext, handler

log = logging.getLogger(__name__)

JOB = "look_at_places"
LIVE = "p.trashed_at IS NULL AND p.is_back_scan = 0"

LIKELY = 0.75        # suggested and ticked
MAYBE = 0.6          # offered, unticked
LOOK_GROUP = 0.8     # how alike two unplaced photos must look to be grouped
COPY_BITS = 6        # differing bits (of 64) for two pictures to count as copies
FOLDER_SHARE = 0.8   # of a folder's placed photos, how many must share the place
FOLDER_COVER = 0.2   # and how much of the whole folder they must be: 2 placed in a
                     # folder of 200 scans say little about the other 198
FOLDER_LOOK = 0.6    # how alike a photo must also look for the folder to make it likely
DAY_SHARE = 0.67

SCORES = {"copy": 1.0, "day": 0.9, "folder+look": 0.8, "folder": 0.62}


def _version_tag(sha: str, derivative: int | None) -> str:
    return f"{sha[:12]}.{derivative or 0}"


# --- Looking at photos ----------------------------------------------------------------


def dhash(img: Image.Image) -> str:
    """64-bit difference hash: is each pixel of a 9×8 grey picture brighter than
    the one to its right. Copies of a picture differ in a few bits at most."""
    g = np.asarray(img.convert("L").resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def _thumb(archive: Archive, row: sqlite3.Row) -> Image.Image:
    thumb = archive.thumb_path(row["sha256"])
    if thumb.is_file():
        with Image.open(thumb) as im:
            return im.convert("RGB")
    img, _ = imaging.load_rgb(archive.path(row["original_path"]), max_side=imaging.THUMB_SIZE)
    img.thumbnail((imaging.THUMB_SIZE, imaging.THUMB_SIZE))
    return img


def _todo_query(with_scenes: bool, limit: str = "") -> str:
    todo = "p.phash IS NULL"
    if with_scenes:
        todo += " OR p.id NOT IN (SELECT photo_id FROM photo_scenes)"
    return (f"SELECT p.id, p.sha256, p.original_path, p.phash FROM photos p WHERE {LIVE} AND ({todo}) "
            f"ORDER BY p.id {limit}")


def scan_photo(archive: Archive, row: sqlite3.Row, with_scene: bool) -> None:
    try:
        img: Image.Image | None = _thumb(archive, row)
    except Exception as e:  # noqa: BLE001  (an unreadable photo mustn't stop the rest)
        log.warning("Couldn't look at photo %s: %s", row["id"], e)
        img = None
    vec = None
    if with_scene and img is not None:
        vec = scenes.embed(img)
    with archive.db() as conn:
        if row["phash"] is None:
            conn.execute("UPDATE photos SET phash = ? WHERE id = ?", (dhash(img) if img else "", row["id"]))
        if with_scene:
            conn.execute("INSERT OR IGNORE INTO photo_scenes (photo_id, model, embedding) VALUES (?, ?, ?)",
                         (row["id"], scenes.MODEL_NAME, vec.tobytes() if vec is not None else None))


def _active_job(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM jobs WHERE type = ? AND status IN ('queued','running') "
                        "ORDER BY id LIMIT 1", (JOB,)).fetchone()


def ensure_scan(archive: Archive | None) -> int | None:
    """Queue a look at photos not looked at yet. The copy hint needs no
    download, so this runs whether or not the Places pack is installed."""
    if archive is None:
        return None
    with archive.db() as conn:
        if _active_job(conn) is not None:
            return None
        if conn.execute(_todo_query(scenes.installed(), "LIMIT 1")).fetchone() is None:
            return None
    return jobs.enqueue(archive, JOB, {})


@handler(JOB)
def run_look_at_places(ctx: JobContext) -> dict:
    with_scenes = scenes.installed()
    with ctx.archive.db() as conn:
        todo = conn.execute(f"SELECT COUNT(*) FROM ({_todo_query(with_scenes)})").fetchone()[0]
    stats = {"photos": 0, "scenes": with_scenes}
    ctx.result = stats
    ctx.progress(0, "Looking at where photos were taken…", force=True)
    try:
        while True:
            with ctx.archive.db() as conn:
                row = conn.execute(_todo_query(with_scenes, "LIMIT 1")).fetchone()
                waiting = jobs.someone_waiting(conn)
            if row is None:
                break
            ctx.raise_if_cancelled()
            if waiting:  # step aside for whatever someone asked for, then carry on
                with ctx.archive.db() as conn:
                    conn.execute("UPDATE jobs SET dismissed = 1 WHERE id = ?", (ctx.job_id,))
                jobs.enqueue(ctx.archive, JOB, {})
                return stats
            scan_photo(ctx.archive, row, with_scenes)
            stats["photos"] += 1
            ctx.progress(stats["photos"] / max(todo, 1),
                         f"Looking at places: {stats['photos']:,} of {todo:,} photos")
    finally:
        scenes.release()
    ctx.progress(1, "Finished looking at places", force=True)
    return stats


# --- The hints ---------------------------------------------------------------------


@dataclass
class _Place:
    key: str
    name: str
    point: dict[str, Any] | None
    photos: list[int] = field(default_factory=list)   # indexes into _Photos


@dataclass
class _Photos:
    ids: np.ndarray
    v: list[str]
    key: list[str]            # place key, "" when unplaced
    unplaced: np.ndarray      # bool: no name and no spot on the map
    folder: list[str]
    day: list[str]            # "" unless the date is known to the day
    hash: np.ndarray          # uint64
    has_hash: np.ndarray      # bool
    vec: np.ndarray           # (n, DIMS)
    has_vec: np.ndarray       # bool
    places: list[_Place]
    place_of: dict[str, int]  # key -> index into places


_vec_lock = threading.Lock()
_vectors: dict[str, dict[int, np.ndarray]] = {}


def _useful_hash(h: str | None) -> bool:
    # A blank or nearly plain picture hashes to almost all 0s or 1s: every
    # blank picture would be a "copy" of every other.
    return bool(h) and len(h) == 16 and 8 <= bin(int(h, 16)).count("1") <= 56


def _load(archive: Archive, conn: sqlite3.Connection) -> _Photos:
    rows = conn.execute(
        "SELECT p.id, p.sha256, p.primary_derivative_id, p.location, p.place_lat, p.place_lon, "
        "p.place_precision, p.source_folder, p.date_precision, p.sort_date_start, p.phash "
        f"FROM photos p WHERE {LIVE} ORDER BY p.id"
    ).fetchall()
    ids = np.array([r["id"] for r in rows], dtype=np.int64)
    with _vec_lock:
        cache = _vectors.setdefault(str(archive.root), {})
        known = {int(r[0]) for r in conn.execute("SELECT photo_id FROM photo_scenes WHERE embedding IS NOT NULL")}
        missing = [int(i) for i in ids if int(i) in known and int(i) not in cache]
        for start in range(0, len(missing), 500):
            chunk = missing[start:start + 500]
            for pid, blob in conn.execute(
                f"SELECT photo_id, embedding FROM photo_scenes WHERE photo_id IN ({','.join('?' * len(chunk))})", chunk
            ):
                cache[pid] = np.frombuffer(blob, dtype=np.float32)
        has_vec = np.array([int(i) in cache for i in ids], dtype=bool)
        vec = np.zeros((len(ids), scenes.DIMS), dtype=np.float32)
        for k in np.flatnonzero(has_vec):
            vec[k] = cache[int(ids[k])]

    keys, names, points = [], {}, {}
    for r in rows:
        name = (r["location"] or "").strip()
        k = places.key(name) if name else ""
        keys.append(k)
        if k:
            names.setdefault(k, Counter())[name] += 1
            if r["place_lat"] is not None:
                points.setdefault(k, Counter())[(r["place_lat"], r["place_lon"], r["place_precision"])] += 1
    place_list: list[_Place] = []
    place_of: dict[str, int] = {}
    for k in sorted(names):
        pt = points.get(k)
        lat, lon, precision = pt.most_common(1)[0][0] if pt else (None, None, None)
        place_of[k] = len(place_list)
        place_list.append(_Place(k, names[k].most_common(1)[0][0],
                                 {"lat": lat, "lon": lon, "precision": precision} if pt else None))
    for i, k in enumerate(keys):
        if k:
            place_list[place_of[k]].photos.append(i)

    hashes = [r["phash"] for r in rows]
    return _Photos(
        ids=ids,
        v=[_version_tag(r["sha256"], r["primary_derivative_id"]) for r in rows],
        key=keys,
        unplaced=np.array([not k and r["place_lat"] is None for k, r in zip(keys, rows)], dtype=bool),
        folder=[(r["source_folder"] or "").lower() for r in rows],
        day=[r["sort_date_start"][:10] if r["date_precision"] == "day" and r["sort_date_start"] else "" for r in rows],
        hash=np.array([int(h, 16) if _useful_hash(h) else 0 for h in hashes], dtype=np.uint64),
        has_hash=np.array([_useful_hash(h) for h in hashes], dtype=bool),
        vec=vec,
        has_vec=has_vec,
        places=place_list,
        place_of=place_of,
    )


def _rejections(conn: sqlite3.Connection) -> set[tuple[int, str]]:
    return {(r[0], r[1]) for r in conn.execute("SELECT photo_id, place_key FROM place_rejections")}


@dataclass
class _Guesses:
    data: _Photos
    unplaced: np.ndarray   # indexes into data
    best: np.ndarray       # index into data.places, -1 for none
    score: np.ndarray
    why: list[dict[str, Any] | None]


def _guess(d: _Photos, rejected: set[tuple[int, str]]) -> _Guesses:
    """For each photo with no place, the named place the hints point to most."""
    unplaced = np.flatnonzero(d.unplaced)
    n_u, n_k = len(unplaced), len(d.places)
    empty = _Guesses(d, unplaced, np.full(n_u, -1), np.zeros(n_u, np.float32), [None] * n_u)
    if n_u == 0 or n_k == 0:
        return empty
    placed = np.array([i for p in d.places for i in p.photos], dtype=np.int64)
    pk = np.array([k for k, p in enumerate(d.places) for _ in p.photos], dtype=np.int64)

    copy = np.zeros((n_u, n_k), dtype=bool)
    hp = placed[d.has_hash[placed]]
    hk = pk[d.has_hash[placed]]
    if len(hp):
        for start in range(0, n_u, 512):
            rows = unplaced[start:start + 512]
            ok = d.has_hash[rows]
            diff = np.bitwise_count(d.hash[rows][:, None] ^ d.hash[hp][None, :])
            r, c = np.nonzero((diff <= COPY_BITS) & ok[:, None])
            copy[r + start, hk[c]] = True

    look = np.full((n_u, n_k), -1.0, dtype=np.float32)
    vp = placed[d.has_vec[placed]]
    vk = pk[d.has_vec[placed]]
    if len(vp):
        order = np.argsort(vk, kind="stable")
        vp, vk = vp[order], vk[order]
        firsts = np.flatnonzero(np.r_[True, vk[1:] != vk[:-1]])
        cols = vk[firsts]
        pv = d.vec[vp]
        for start in range(0, n_u, 512):
            rows = unplaced[start:start + 512]
            sims = d.vec[rows] @ pv.T
            block = np.maximum.reduceat(sims, firsts, axis=1)
            block[~d.has_vec[rows]] = -1.0
            look[start:start + len(rows), cols] = block

    day_n = np.zeros((n_u, n_k), dtype=np.int32)
    folder_n = np.zeros((n_u, n_k), dtype=np.int32)
    by_day: dict[str, Counter] = {}
    by_folder: dict[str, Counter] = {}
    folder_size = Counter(f for f in d.folder if f)
    for i, k in zip(placed, pk):
        if d.day[i]:
            by_day.setdefault(d.day[i], Counter())[k] += 1
        if d.folder[i]:
            by_folder.setdefault(d.folder[i], Counter())[k] += 1
    for u, i in enumerate(unplaced):
        for table, share, out, least in ((by_day, DAY_SHARE, day_n, 1), (by_folder, FOLDER_SHARE, folder_n, 2)):
            counts = table.get(d.day[i] if table is by_day else d.folder[i])
            if counts:
                total = sum(counts.values())
                folder = table is by_folder
                for k, n in counts.items():
                    if n >= least and n / total >= share and (not folder or n >= FOLDER_COVER * folder_size[d.folder[i]]):
                        out[u, k] = n

    score = np.maximum(look, 0.0)
    score[score < MAYBE] = 0.0
    score = np.maximum(score, np.where(folder_n > 0, SCORES["folder"], 0.0))
    score = np.maximum(score, np.where((folder_n > 0) & (look >= FOLDER_LOOK), SCORES["folder+look"], 0.0))
    score = np.maximum(score, np.where(day_n > 0, SCORES["day"], 0.0))
    score = np.maximum(score, np.where(copy, SCORES["copy"], 0.0)).astype(np.float32)
    if rejected:
        row_of = {int(d.ids[i]): u for u, i in enumerate(unplaced)}
        for pid, key in rejected:
            if pid in row_of and key in d.place_of:
                score[row_of[pid], d.place_of[key]] = 0.0

    k = score.argmax(axis=1)
    best_score = score[np.arange(n_u), k]
    best = np.where(best_score >= MAYBE, k, -1)
    why: list[dict[str, Any] | None] = []
    for u in range(n_u):
        kk = int(best[u])
        if kk < 0:
            why.append(None)
        elif copy[u, kk]:
            why.append({"kind": "copy"})
        elif day_n[u, kk]:
            why.append({"kind": "day", "count": int(day_n[u, kk])})
        elif folder_n[u, kk]:
            why.append({"kind": "folder", "count": int(folder_n[u, kk]), "looks": bool(look[u, kk] >= FOLDER_LOOK)})
        else:
            why.append({"kind": "look"})
    return _Guesses(d, unplaced, best, best_score, why)


_cache_lock = threading.Lock()
_cache: dict[str, tuple[tuple, _Guesses]] = {}


def _signature(conn: sqlite3.Connection) -> tuple:
    return (
        tuple(conn.execute("SELECT COUNT(*), MAX(updated_at), SUM(phash IS NOT NULL), SUM(trashed_at IS NULL) "
                           "FROM photos").fetchone()),
        conn.execute("SELECT COUNT(*) FROM photo_scenes").fetchone()[0],
        conn.execute("SELECT COUNT(*) FROM place_rejections").fetchone()[0],
        tuple(conn.execute("SELECT COUNT(*), SUM(undone) FROM metadata_history").fetchone()),  # undo
    )


def _guesses(archive: Archive) -> _Guesses:
    with archive.db() as conn:
        sig = _signature(conn)
        with _cache_lock:
            hit = _cache.get(str(archive.root))
            if hit and hit[0] == sig:
                return hit[1]
        g = _guess(_load(archive, conn), _rejections(conn))
    with _cache_lock:
        _cache[str(archive.root)] = (sig, g)
    return g


def _photo_out(g: _Guesses, u: int) -> dict[str, Any]:
    i = int(g.unplaced[u])
    return {"id": int(g.data.ids[i]), "v": g.data.v[i], "score": round(float(g.score[u]), 3), "why": g.why[u]}


def _place_out(d: _Photos, k: int) -> dict[str, Any]:
    p = d.places[k]
    cover = p.photos[-1]
    return {"key": p.key, "name": p.name, "point": p.point, "count": len(p.photos),
            "cover": {"id": int(d.ids[cover]), "v": d.v[cover]}}


def used_names(archive: Archive) -> list[dict[str, Any]]:
    """Every place written on a photo so far, most used first: offered while
    typing a place, with the spot it's usually put at on the map."""
    names: dict[str, Counter] = {}
    spots: dict[str, Counter] = {}
    with archive.db() as conn:
        for name, lat, lon, precision in conn.execute(
            f"SELECT TRIM(p.location), p.place_lat, p.place_lon, p.place_precision FROM photos p "
            f"WHERE {LIVE} AND TRIM(COALESCE(p.location, '')) <> ''"
        ):
            k = places.key(name)
            names.setdefault(k, Counter())[name] += 1
            if lat is not None:
                spots.setdefault(k, Counter())[(lat, lon, precision)] += 1
    out = []
    for k, spellings in names.items():
        spot = spots[k].most_common(1)[0][0] if k in spots else None
        out.append({"name": spellings.most_common(1)[0][0], "count": sum(spellings.values()),
                    "point": {"lat": spot[0], "lon": spot[1], "precision": spot[2]} if spot else None})
    out.sort(key=lambda p: (-p["count"], p["name"].lower()))
    return out


def overview(archive: Archive) -> dict[str, Any]:
    """The named places with how many photos might also be there, and how the
    look at photos is going."""
    g = _guesses(archive)
    d = g.data
    review = Counter(int(k) for k, s in zip(g.best, g.score) if k >= 0 and s >= LIKELY)
    with archive.db() as conn:
        job = _active_job(conn)
        total, looked, hashed = conn.execute(
            f"SELECT COUNT(*), SUM(p.id IN (SELECT photo_id FROM photo_scenes)), SUM(p.phash IS NOT NULL) "
            f"FROM photos p WHERE {LIVE}").fetchone()
    named = sorted(range(len(d.places)), key=lambda k: (-len(d.places[k].photos), d.places[k].name.lower()))
    return {
        "installed": scenes.installed(),
        "photos": total or 0,
        "looked": looked or 0,
        "hashed": hashed or 0,
        "scanning": job is not None,
        "job_id": job["id"] if job else None,
        "unplaced": int(d.unplaced.sum()),
        "places": [{**_place_out(d, k), "review": review.get(k, 0)} for k in named],
    }


def suggestions(archive: Archive, key: str) -> dict[str, Any]:
    g = _guesses(archive)
    k = g.data.place_of.get(key)
    if k is None:
        raise LookupError("That place isn't on any photo.")
    likely, maybe = [], []
    for u in np.flatnonzero(g.best == k):
        (likely if g.score[u] >= LIKELY else maybe).append(_photo_out(g, int(u)))
    likely.sort(key=lambda x: -x["score"])
    maybe.sort(key=lambda x: -x["score"])
    return {"place": _place_out(g.data, k), "likely": likely, "maybe": maybe[:120]}


def photo_suggestion(archive: Archive, photo_id: int) -> dict[str, Any] | None:
    g = _guesses(archive)
    hits = np.flatnonzero(g.data.ids[g.unplaced] == photo_id)
    if not len(hits) or g.best[hits[0]] < 0:
        return None
    u = int(hits[0])
    p = g.data.places[int(g.best[u])]
    return {"key": p.key, "name": p.name, "point": p.point, "score": round(float(g.score[u]), 3),
            "likely": bool(g.score[u] >= LIKELY), "why": g.why[u]}


def groups(archive: Archive) -> list[dict[str, Any]]:
    """Photos with no place, and no likely named place, that seem to be from
    the same place as each other: copies, the same day, or looking alike."""
    from .facematch import _chinese_whispers

    g = _guesses(archive)
    d = g.data
    pool = g.unplaced[g.score < LIKELY]
    n = len(pool)
    edges: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    if n > 1:
        has_vec = d.has_vec[pool]
        has_hash = d.has_hash[pool]
        for start in range(0, n, 512):
            rows = pool[start:start + 512]
            w = np.zeros((len(rows), n), dtype=np.float32)
            sims = d.vec[rows] @ d.vec[pool].T
            ok = has_vec[start:start + len(rows), None] & has_vec[None, :]
            w = np.where(ok & (sims >= LOOK_GROUP), sims, w)
            diff = np.bitwise_count(d.hash[rows][:, None] ^ d.hash[pool][None, :])
            twin = (diff <= COPY_BITS) & has_hash[start:start + len(rows), None] & has_hash[None, :]
            w = np.where(twin, 1.0, w)
            r, c = np.nonzero(w > 0)
            keep = c > r + start
            if keep.any():
                edges.append((r[keep] + start, c[keep], w[r[keep], c[keep]]))
        days: dict[str, list[int]] = {}
        for j, i in enumerate(pool):
            if d.day[i]:
                days.setdefault(d.day[i], []).append(j)
        for members in days.values():
            if 1 < len(members) <= 60:  # a day with more is probably a guess, not a known date
                a, b = np.triu_indices(len(members), 1)
                m = np.array(members)
                edges.append((m[a], m[b], np.full(len(a), 0.9, dtype=np.float32)))
    labels = _chinese_whispers(n, edges)
    out = []
    for lab in np.unique(labels):
        members = pool[labels == lab]
        if len(members) < 2:
            continue
        out.append({"count": int(len(members)),
                    "photos": [{"id": int(d.ids[i]), "v": d.v[i]} for i in members]})
    out.sort(key=lambda x: -x["count"])
    return out


# --- Naming places -----------------------------------------------------------------


def apply_place(archive: Archive, photo_ids: list[int], name: str, point: dict[str, Any] | None,
                rejected_ids: list[int] | None = None, rejected_key: str | None = None) -> list[int]:
    """Write a place on photos, with undo. With no spot on the map given, a
    place already used elsewhere brings its spot along. Photos the person
    unticked are remembered as not being there."""
    name = name.strip()
    if not name:
        raise ValueError("Type the name of the place.")
    key = places.key(name)
    if point is None:
        g = _guesses(archive)
        k = g.data.place_of.get(key)
        if k is not None:
            point = g.data.places[k].point
    changes: dict[str, Any] = {"location": name}
    if point and point.get("lat") is not None:
        changes["place"] = point
    with archive.db() as conn:
        live = [r[0] for r in conn.execute(
            f"SELECT p.id FROM photos p WHERE {LIVE} AND p.id IN ({','.join('?' * len(photo_ids))})", photo_ids)
        ] if photo_ids else []
        changed = metadata.apply_edit(conn, live, changes)
        for pid in rejected_ids or []:
            conn.execute("INSERT OR IGNORE INTO place_rejections (photo_id, place_key) VALUES (?, ?)",
                         (pid, rejected_key or key))
    return changed


def reject(archive: Archive, photo_id: int, key: str) -> None:
    with archive.db() as conn:
        conn.execute("INSERT OR IGNORE INTO place_rejections (photo_id, place_key) VALUES (?, ?)", (photo_id, key))
