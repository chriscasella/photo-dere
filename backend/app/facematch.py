"""Faces in the archive: finding them, suggesting who they are, naming them.

The find_faces job looks at each photo once (its 2048-pixel preview) and
stores every face it finds with its recognition numbers. From those:

* A face that looks like someone already named is suggested for that person:
  "Is this Uncle Joe?". Only faces a person has confirmed count as examples.
* Faces that look like each other but like no one named are grouped, so a
  whole group can be named at once ("Who is this? In 14 photos").
* Someone named in photos by hand before faces were found has no examples
  yet; the face that keeps turning up in those photos is offered as them.

Naming a face adds the person to the photo's people (with undo, and in the
photo's sidecar). Removing a person from a photo un-names their face there.
Nothing is ever named without a person confirming it."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image

from . import imaging, jobs, metadata
from .ai import faces as ai_faces
from .archive import Archive
from .jobs import JobContext, handler

log = logging.getLogger(__name__)

JOB = "find_faces"
LIKELY = 0.36   # suggested and ticked: the same person scores above this ~90% of the time
MAYBE = 0.28    # offered, unticked: different people almost never score this high
GROUP = 0.45    # stricter, for grouping faces no one has named yet
CROP_SIZE = 192
LIVE = "p.trashed_at IS NULL AND p.is_back_scan = 0"


# --- Finding faces ---------------------------------------------------------------


def crop_path(archive: Archive, face_id: int) -> Path:
    return archive.root / "cache" / "faces" / f"{face_id // 1000:03d}" / f"{face_id}.webp"


def _scan_image(archive: Archive, row: sqlite3.Row) -> Image.Image:
    preview = archive.preview_path(row["sha256"])
    if preview.is_file():
        with Image.open(preview) as im:
            return im.convert("RGB")
    img, _ = imaging.load_rgb(archive.path(row["original_path"]), max_side=imaging.PREVIEW_SIZE)
    img.thumbnail((imaging.PREVIEW_SIZE, imaging.PREVIEW_SIZE), Image.Resampling.LANCZOS)
    return img


def _save_crop(archive: Archive, face_id: int, img: Image.Image, box: tuple[float, ...]) -> None:
    dest = crop_path(archive, face_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    ai_faces.crop(img, box, CROP_SIZE).save(dest, "WEBP", quality=85)


def crop_file(archive: Archive, face_id: int) -> Path | None:
    """The face's little picture, made again from the photo if it's missing."""
    dest = crop_path(archive, face_id)
    if dest.is_file():
        return dest
    with archive.db() as conn:
        row = conn.execute(
            "SELECT f.bbox_json, p.sha256, p.original_path FROM face_tags f JOIN photos p ON p.id = f.photo_id "
            "WHERE f.id = ?", (face_id,)).fetchone()
    if row is None:
        return None
    try:
        img = _scan_image(archive, row)
    except Exception:  # noqa: BLE001
        log.exception("Couldn't make the picture of face %s", face_id)
        return None
    _save_crop(archive, face_id, img, tuple(json.loads(row["bbox_json"])))
    return dest


def scan_photo(archive: Archive, row: sqlite3.Row) -> int:
    """Find and store the faces in one photo. Returns how many were found."""
    try:
        img = _scan_image(archive, row)
        found = ai_faces.find_faces(img)
    except imaging.UnreadableImageError as e:
        log.warning("Couldn't look for faces in photo %s: %s", row["id"], e)
        img, found = None, []
    with archive.db() as conn:
        if conn.execute("SELECT 1 FROM face_scans WHERE photo_id = ?", (row["id"],)).fetchone():
            return 0
        ids = []
        for f in found:
            ids.append(conn.execute(
                "INSERT INTO face_tags (photo_id, bbox_json, embedding_blob, score) VALUES (?, ?, ?, ?)",
                (row["id"], json.dumps([round(v, 5) for v in f.box]), f.embedding.astype(np.float32).tobytes(),
                 round(f.score, 4)),
            ).lastrowid)
        conn.execute("INSERT INTO face_scans (photo_id, model, faces) VALUES (?, ?, ?)",
                     (row["id"], ai_faces.MODEL_NAME, len(found)))
    for face_id, f in zip(ids, found):
        try:
            _save_crop(archive, face_id, img, f.box)
        except OSError:
            log.exception("Couldn't save the picture of face %s", face_id)
    return len(found)


def _unscanned_query(limit: str = "") -> str:
    return (f"SELECT p.id, p.sha256, p.original_path FROM photos p WHERE {LIVE} "
            f"AND p.id NOT IN (SELECT photo_id FROM face_scans) ORDER BY p.id {limit}")


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    total, scanned = conn.execute(
        f"SELECT COUNT(*), SUM(p.id IN (SELECT photo_id FROM face_scans)) FROM photos p WHERE {LIVE}"
    ).fetchone()
    found = conn.execute(f"SELECT COUNT(*) FROM face_tags f JOIN photos p ON p.id = f.photo_id WHERE {LIVE}").fetchone()[0]
    return {"photos": total or 0, "scanned": scanned or 0, "faces": found or 0}


def _active_job(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM jobs WHERE type = ? AND status IN ('queued','running') "
                        "ORDER BY id LIMIT 1", (JOB,)).fetchone()


def ensure_scan(archive: Archive | None) -> int | None:
    """Queue a look for faces if the pack is installed and photos are waiting."""
    if archive is None or not ai_faces.installed():
        return None
    with archive.db() as conn:
        if _active_job(conn) is not None:
            return None
        if conn.execute(_unscanned_query("LIMIT 1")).fetchone() is None:
            return None
    return jobs.enqueue(archive, JOB, {})


@handler(JOB)
def run_find_faces(ctx: JobContext) -> dict:
    if not ai_faces.installed():
        raise RuntimeError("The Faces pack isn't installed.")
    with ctx.archive.db() as conn:
        todo = conn.execute(f"SELECT COUNT(*) FROM ({_unscanned_query()})").fetchone()[0]
    stats = {"photos": 0, "faces": 0}
    ctx.result = stats
    ctx.progress(0, "Looking for faces…", force=True)
    try:
        while True:
            with ctx.archive.db() as conn:
                row = conn.execute(_unscanned_query("LIMIT 1")).fetchone()
                # Step aside for anything someone asked for meanwhile, then carry on.
                waiting = jobs.someone_waiting(conn)
            if row is None:
                break
            ctx.raise_if_cancelled()
            if waiting:
                with ctx.archive.db() as conn:
                    conn.execute("UPDATE jobs SET dismissed = 1 WHERE id = ?", (ctx.job_id,))
                jobs.enqueue(ctx.archive, JOB, {})
                return stats
            stats["faces"] += scan_photo(ctx.archive, row)
            stats["photos"] += 1
            ctx.progress(stats["photos"] / max(todo, 1),
                         f"Looking for faces: {stats['photos']:,} of {todo:,} photos")
    finally:
        ai_faces.release()
    ctx.progress(1, "Finished looking for faces", force=True)
    return stats


# --- Who looks like whom ------------------------------------------------------------

_vec_lock = threading.Lock()
_vectors: dict[str, dict[int, np.ndarray]] = {}   # archive root -> face id -> numbers (they never change)


@dataclass
class _Faces:
    ids: np.ndarray        # (n,)
    photo: np.ndarray      # (n,)
    person: np.ndarray     # (n,) 0 when unnamed
    confirmed: np.ndarray  # (n,) bool
    ignored: np.ndarray    # (n,) bool
    score: np.ndarray      # (n,) finder confidence
    vec: np.ndarray        # (n, 512)


def _load(archive: Archive, conn: sqlite3.Connection) -> _Faces:
    rows = conn.execute(
        "SELECT f.id, f.photo_id, COALESCE(f.person_id, 0), f.confirmed, f.ignored, f.score "
        f"FROM face_tags f JOIN photos p ON p.id = f.photo_id WHERE {LIVE} ORDER BY f.id"
    ).fetchall()
    ids = np.array([r[0] for r in rows], dtype=np.int64)
    with _vec_lock:
        cache = _vectors.setdefault(str(archive.root), {})
        missing = [int(i) for i in ids if int(i) not in cache]
        for start in range(0, len(missing), 500):
            chunk = missing[start:start + 500]
            for fid, blob in conn.execute(
                f"SELECT id, embedding_blob FROM face_tags WHERE id IN ({','.join('?' * len(chunk))})", chunk
            ):
                cache[fid] = np.frombuffer(blob, dtype=np.float32) if blob else np.zeros(512, np.float32)
        vec = np.stack([cache[int(i)] for i in ids]) if len(ids) else np.zeros((0, 512), np.float32)
    return _Faces(
        ids=ids,
        photo=np.array([r[1] for r in rows], dtype=np.int64),
        person=np.array([r[2] for r in rows], dtype=np.int64),
        confirmed=np.array([bool(r[3]) for r in rows], dtype=bool),
        ignored=np.array([bool(r[4]) for r in rows], dtype=bool),
        score=np.array([r[5] for r in rows], dtype=np.float32),
        vec=vec,
    )


def _rejections(conn: sqlite3.Connection) -> set[tuple[int, int]]:
    return {(r[0], r[1]) for r in conn.execute("SELECT face_id, person_id FROM face_rejections")}


@dataclass
class _Guesses:
    faces: _Faces
    unnamed: np.ndarray    # indexes into faces of unnamed, not ignored faces
    best: np.ndarray       # best person id for each (0: none)
    best_score: np.ndarray


def _guess(faces: _Faces, rejected: set[tuple[int, int]]) -> _Guesses:
    """For each unnamed face, the named person it looks most like."""
    unnamed = np.flatnonzero((faces.person == 0) & ~faces.ignored)
    known = np.flatnonzero((faces.person != 0) & faces.confirmed)
    best = np.zeros(len(unnamed), dtype=np.int64)
    best_score = np.zeros(len(unnamed), dtype=np.float32)
    if len(unnamed) == 0 or len(known) == 0:
        return _Guesses(faces, unnamed, best, best_score)
    people = np.unique(faces.person[known])
    sims = faces.vec[unnamed] @ faces.vec[known].T
    per = np.full((len(unnamed), len(people)), -1.0, dtype=np.float32)
    col = np.searchsorted(people, faces.person[known])
    for j in range(len(people)):
        per[:, j] = sims[:, col == j].max(axis=1)
    # Someone appears once in a photo: if they're named there already, it isn't them.
    row_of_photo: dict[int, list[int]] = {}
    for i, fi in enumerate(unnamed):
        row_of_photo.setdefault(int(faces.photo[fi]), []).append(i)
    for photo, person in zip(faces.photo[known], faces.person[known]):
        rows = row_of_photo.get(int(photo))
        if rows:
            per[rows, np.searchsorted(people, person)] = -1.0
    if rejected:
        row_of_face = {int(faces.ids[fi]): i for i, fi in enumerate(unnamed)}
        for face, person in rejected:
            j = int(np.searchsorted(people, person))
            if face in row_of_face and j < len(people) and people[j] == person:
                per[row_of_face[face], j] = -1.0
    j = per.argmax(axis=1)
    best_score = per[np.arange(len(unnamed)), j]
    best = np.where(best_score >= MAYBE, people[j], 0)
    return _Guesses(faces, unnamed, best, best_score)


def _face_out(faces: _Faces, i: int, score: float | None = None) -> dict[str, Any]:
    out = {"id": int(faces.ids[i]), "photo_id": int(faces.photo[i])}
    if score is not None:
        out["score"] = round(float(score), 3)
    return out


def _from_tagged(conn: sqlite3.Connection, g: _Guesses, person_id: int,
                 rejected: set[tuple[int, int]]) -> list[dict[str, Any]]:
    """For someone named by hand but with no face yet: the face that keeps
    turning up in the photos they're named in."""
    f = g.faces
    tagged = {r[0] for r in conn.execute(
        f"SELECT pp.photo_id FROM photo_persons pp JOIN photos p ON p.id = pp.photo_id WHERE pp.person_id = ? AND {LIVE}",
        (person_id,))}
    cand = np.array([i for i in g.unnamed if int(f.photo[i]) in tagged
                     and (int(f.ids[i]), person_id) not in rejected], dtype=np.int64)
    if len(cand) == 0:
        return []
    photos = f.photo[cand]
    if len(np.unique(photos)) == 1:
        # Only one photo to go on: a face alone in it is them; among several, who knows.
        return [_face_out(f, int(cand[0]))] if len(cand) == 1 else []
    sims = f.vec[cand] @ f.vec[cand].T
    coverage = np.array([len(np.unique(photos[sims[k] >= LIKELY])) for k in range(len(cand))])
    seed = int(np.lexsort((-f.score[cand], -coverage))[0])
    if coverage[seed] < 2:
        return []
    picked = []
    for photo in np.unique(photos):
        here = np.flatnonzero((photos == photo) & (sims[seed] >= LIKELY))
        if len(here):
            k = here[sims[seed][here].argmax()]
            picked.append(_face_out(f, int(cand[k]), sims[seed][k]))
    return sorted(picked, key=lambda x: -x.get("score", 0))


def suggestions(archive: Archive, person_id: int) -> dict[str, Any]:
    with archive.db() as conn:
        person = conn.execute("SELECT id, name FROM persons WHERE id = ?", (person_id,)).fetchone()
        if person is None:
            raise LookupError("That person isn't in the archive.")
        faces = _load(archive, conn)
        rejected = _rejections(conn)
        g = _guess(faces, rejected)
        examples = int(((faces.person == person_id) & faces.confirmed).sum())
        likely, maybe, source = [], [], "faces"
        if examples:
            for k in np.flatnonzero(g.best == person_id):
                entry = _face_out(faces, int(g.unnamed[k]), g.best_score[k])
                (likely if g.best_score[k] >= LIKELY else maybe).append(entry)
            likely.sort(key=lambda x: -x["score"])
            maybe.sort(key=lambda x: -x["score"])
        else:
            likely, source = _from_tagged(conn, g, person_id, rejected), "tagged"
    return {"person": {"id": person["id"], "name": person["name"]}, "examples": examples,
            "source": source, "likely": likely, "maybe": maybe[:120]}


def _chinese_whispers(n: int, edges: list[tuple[np.ndarray, np.ndarray, np.ndarray]], rounds: int = 12) -> np.ndarray:
    """Group a graph's nodes: each repeatedly takes the label most of its
    neighbors share. Unlike joining everything connected, a chain of
    look-alikes doesn't merge two different people."""
    if not edges:
        return np.arange(n)
    a = np.concatenate([e[0] for e in edges])
    b = np.concatenate([e[1] for e in edges])
    w = np.concatenate([e[2] for e in edges])
    src = np.concatenate([a, b])
    dst = np.concatenate([b, a])
    wt = np.concatenate([w, w])
    order = np.argsort(src, kind="stable")
    src, dst, wt = src[order], dst[order], wt[order]
    starts = np.searchsorted(src, np.arange(n + 1))
    labels = np.arange(n)
    rng = np.random.default_rng(0)
    for _ in range(rounds):
        changed = False
        for node in rng.permutation(n):
            s, e = starts[node], starts[node + 1]
            if s == e:
                continue
            totals: dict[int, float] = {}
            for nb, weight in zip(dst[s:e], wt[s:e]):
                lab = int(labels[nb])
                totals[lab] = totals.get(lab, 0.0) + float(weight)
            top = max(totals.items(), key=lambda kv: (kv[1], -kv[0]))[0]
            if top != labels[node]:
                labels[node] = top
                changed = True
        if not changed:
            break
    return labels


_group_cache: dict[str, tuple[bytes, list[dict[str, Any]]]] = {}


def groups(archive: Archive) -> list[dict[str, Any]]:
    """Unnamed faces that look like each other but not like anyone named."""
    with archive.db() as conn:
        faces = _load(archive, conn)
        g = _guess(faces, _rejections(conn))
    pool = g.unnamed[g.best_score < LIKELY] if len(g.unnamed) else g.unnamed
    key = faces.ids[pool].tobytes()
    cached = _group_cache.get(str(archive.root))
    if cached and cached[0] == key:
        return cached[1]
    vec = faces.vec[pool]
    edges = []
    for start in range(0, len(pool), 1024):
        sims = vec[start:start + 1024] @ vec.T
        r, c = np.nonzero(sims >= GROUP)
        keep = c > r + start
        edges.append((r[keep] + start, c[keep], sims[r[keep], c[keep]]))
    labels = _chinese_whispers(len(pool), [e for e in edges if len(e[0])])
    out = []
    for lab in np.unique(labels):
        members = np.flatnonzero(labels == lab)
        photos = np.unique(faces.photo[pool[members]])
        if len(photos) < 2:
            continue
        centre = vec[members].mean(axis=0)
        closeness = vec[members] @ centre
        ranked = members[np.argsort(-closeness)]
        # One face per photo: the one most like the rest.
        seen: set[int] = set()
        chosen = []
        for m in ranked:
            p = int(faces.photo[pool[m]])
            if p not in seen:
                seen.add(p)
                chosen.append(int(pool[m]))
        out.append({
            "cover": int(faces.ids[chosen[0]]),
            "count": len(chosen),
            "faces": [_face_out(faces, i) for i in chosen],
        })
    out.sort(key=lambda x: -x["count"])
    _group_cache[str(archive.root)] = (key, out)
    return out


def overview(archive: Archive) -> dict[str, Any]:
    """How the faces are going, and how many suggestions each person has."""
    with archive.db() as conn:
        c = counts(conn)
        job = _active_job(conn)
        faces = _load(archive, conn)
        rejected = _rejections(conn)
        g = _guess(faces, rejected)
        review: dict[int, int] = {}
        for person, s in zip(g.best, g.best_score):
            if person and s >= LIKELY:
                review[int(person)] = review.get(int(person), 0) + 1
        with_examples = set(int(p) for p in faces.person[(faces.person != 0) & faces.confirmed])
        hand_named = [r[0] for r in conn.execute(
            f"SELECT DISTINCT pp.person_id FROM photo_persons pp JOIN photos p ON p.id = pp.photo_id WHERE {LIVE}")]
        for person in hand_named:
            if person not in with_examples:
                n = len(_from_tagged(conn, g, person, rejected))
                if n:
                    review[person] = n
    return {
        "installed": ai_faces.installed(),
        **c,
        "scanning": job is not None,
        "job_id": job["id"] if job else None,
        "unnamed": int(len(g.unnamed)),
        "review": {str(k): v for k, v in review.items()},
    }


# --- Naming --------------------------------------------------------------------


def photo_faces(archive: Archive, photo_id: int) -> list[dict[str, Any]]:
    with archive.db() as conn:
        rows = conn.execute(
            "SELECT f.id, f.bbox_json, f.person_id, f.confirmed, f.ignored, pe.name FROM face_tags f "
            "LEFT JOIN persons pe ON pe.id = f.person_id WHERE f.photo_id = ? ORDER BY f.id", (photo_id,)
        ).fetchall()
        if not rows:
            return []
        faces = _load(archive, conn)
        g = _guess(faces, _rejections(conn))
        guess = {int(faces.ids[i]): (int(p), float(s)) for i, p, s in zip(g.unnamed, g.best, g.best_score) if p}
        names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM persons")}
    out = []
    for r in rows:
        face = {"id": r["id"], "box": json.loads(r["bbox_json"]), "ignored": bool(r["ignored"]),
                "person": {"id": r["person_id"], "name": r["name"]} if r["person_id"] else None,
                "suggestion": None}
        if r["id"] in guess:
            pid, s = guess[r["id"]]
            face["suggestion"] = {"id": pid, "name": names.get(pid, ""), "score": round(s, 3), "likely": s >= LIKELY}
        out.append(face)
    # Left to right, as people would name them.
    out.sort(key=lambda f: f["box"][0])
    return out


def _faces_rows(conn: sqlite3.Connection, face_ids: Iterable[int]) -> list[sqlite3.Row]:
    ids = sorted({int(i) for i in face_ids})
    if not ids:
        return []
    return conn.execute(f"SELECT id, photo_id, person_id FROM face_tags WHERE id IN ({','.join('?' * len(ids))})",
                        ids).fetchall()


def name_faces(archive: Archive, face_ids: list[int], name: str, rejected_ids: Iterable[int] = ()) -> list[int]:
    """Say these faces are `name` (and, optionally, that those aren't).
    Returns the photos whose people changed, for their sidecars."""
    with archive.db() as conn:
        return name_faces_in(conn, face_ids, name, rejected_ids)


def name_faces_in(conn: sqlite3.Connection, face_ids: Iterable[int], name: str, rejected_ids: Iterable[int] = (),
                  batch_id: str | None = None) -> list[int]:
    """name_faces inside a transaction already open (say, a sync from the
    family website, whose history batch credits the editor)."""
    name = " ".join(name.split())
    if not name:
        raise ValueError("Type the person's name.")
    rows = _faces_rows(conn, face_ids)
    # One face per person per photo: the first one asked for wins.
    by_photo: dict[int, int] = {}
    for r in rows:
        by_photo.setdefault(r["photo_id"], r["id"])
    changed = metadata.apply_edit(conn, sorted(by_photo), add={"people": [name]}, batch_id=batch_id) if by_photo else []
    person = conn.execute("SELECT id FROM persons WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    if person is None:
        return changed
    pid = person[0]
    for photo, face in by_photo.items():
        conn.execute("UPDATE face_tags SET person_id = NULL, confirmed = 0 "
                     "WHERE photo_id = ? AND person_id = ? AND id != ?", (photo, pid, face))
        conn.execute("UPDATE face_tags SET person_id = ?, confirmed = 1, ignored = 0 WHERE id = ?", (pid, face))
        conn.execute("DELETE FROM face_rejections WHERE face_id = ? AND person_id = ?", (face, pid))
    for r in _faces_rows(conn, rejected_ids):
        if r["person_id"] is None:
            conn.execute("INSERT OR IGNORE INTO face_rejections (face_id, person_id) VALUES (?, ?)", (r["id"], pid))
    if conn.execute("SELECT cover_face_id FROM persons WHERE id = ?", (pid,)).fetchone()[0] is None and by_photo:
        conn.execute("UPDATE persons SET cover_face_id = ? WHERE id = ?", (next(iter(by_photo.values())), pid))
    return changed


def reject(archive: Archive, face_id: int, person_id: int) -> None:
    """"That isn't them": don't suggest this person for this face again."""
    with archive.db() as conn:
        conn.execute("INSERT OR IGNORE INTO face_rejections (face_id, person_id) "
                     "SELECT ?, id FROM persons WHERE id = ?", (face_id, person_id))


def unname_face(archive: Archive, face_id: int) -> list[int]:
    """The face was named wrongly: forget the name, and take the person off the
    photo unless another face there is them."""
    with archive.db() as conn:
        row = conn.execute("SELECT f.photo_id, f.person_id, pe.name FROM face_tags f "
                           "LEFT JOIN persons pe ON pe.id = f.person_id WHERE f.id = ?", (face_id,)).fetchone()
        if row is None or row["person_id"] is None:
            return []
        conn.execute("UPDATE face_tags SET person_id = NULL, confirmed = 0 WHERE id = ?", (face_id,))
        conn.execute("INSERT OR IGNORE INTO face_rejections (face_id, person_id) VALUES (?, ?)",
                     (face_id, row["person_id"]))
        conn.execute("UPDATE persons SET cover_face_id = NULL WHERE id = ? AND cover_face_id = ?",
                     (row["person_id"], face_id))
        still = conn.execute("SELECT 1 FROM face_tags WHERE photo_id = ? AND person_id = ?",
                             (row["photo_id"], row["person_id"])).fetchone()
        if still:
            return []
        return metadata.apply_edit(conn, [row["photo_id"]], remove={"people": [row["name"]]})


def ignore_face(archive: Archive, face_id: int, ignored: bool) -> None:
    with archive.db() as conn:
        conn.execute("UPDATE face_tags SET ignored = ? WHERE id = ? AND person_id IS NULL", (int(ignored), face_id))


def person_face(conn: sqlite3.Connection, person_id: int) -> int | None:
    """A face to show for someone: their chosen one, else their clearest."""
    row = conn.execute(
        "SELECT COALESCE((SELECT cover_face_id FROM persons WHERE id = ? AND cover_face_id IN "
        "(SELECT id FROM face_tags WHERE person_id = ?)), "
        f"(SELECT f.id FROM face_tags f JOIN photos p ON p.id = f.photo_id WHERE f.person_id = ? AND {LIVE} "
        "ORDER BY f.score DESC LIMIT 1))", (person_id, person_id, person_id)).fetchone()
    return row[0] if row else None
