"""Runs the app for UI tours with a fake Cloudflare, so sharing online can be
clicked through without an account or the Internet:

    python ui_tests/fake_share_server.py PORT

Adds test-only routes: POST /__fake/answer leaves an answer from family in the
fake answers inbox, POST /__fake/edit an editor's change on the website (both
about the first photo of the first album online), and POST /__fake/r2 sets
whether R2 is turned on in the fake account."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))

import uvicorn  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from test_share_publish import FakeCloudflare  # noqa: E402

from app.main import app  # noqa: E402
from app.share import service  # noqa: E402
from app.state import state  # noqa: E402

fake = FakeCloudflare()
service.transport_factory = lambda: fake


class Answer(BaseModel):
    email: str = "amy@example.com"
    who: str = ""
    when: str = ""
    place: str = ""
    story: str = ""


class Edit(BaseModel):
    field: str
    value: str = ""
    base: str = ""
    email: str = "amy@example.com"


class R2(BaseModel):
    state: str  # "ok", "not_enabled", "no_permission"


def first_photo():
    with state.archive.db() as conn:
        return conn.execute(
            "SELECT ap.slug, p.uuid FROM album_publish ap JOIN album_photos x ON x.album_id = ap.album_id "
            "JOIN photos p ON p.id = x.photo_id ORDER BY p.sort_date_start IS NULL, p.sort_date_start LIMIT 1"
        ).fetchone()


def leave_edit(e: Edit):
    row = first_photo()
    (db,) = fake.databases.values()
    db.execute("INSERT INTO edits (album, photo, field, value, base, email, created_at) "
               "VALUES (?, ?, ?, ?, ?, ?, '2026-12-21T09:00:00Z')",
               (row["slug"], row["uuid"], e.field, e.value, e.base, e.email))
    db.commit()
    return {"ok": True}


def set_r2(r: R2):
    fake.r2 = r.state
    return {"ok": True}


def leave_answer(a: Answer):
    row = first_photo()
    (db,) = fake.databases.values()
    db.execute("INSERT INTO answers VALUES (?, ?, ?, ?, ?, ?, ?, ?, '2026-12-20T18:00:00Z')",
               (f"r{len(fake.calls)}", row["slug"], row["uuid"], a.email, a.who, a.when, a.place, a.story))
    db.commit()
    return {"ok": True}


# Ahead of the app's own catch-all route for the web pages.
for path, route in (("/__fake/answer", leave_answer), ("/__fake/edit", leave_edit), ("/__fake/r2", set_r2)):
    app.router.routes.insert(0, APIRoute(path, route, methods=["POST"]))

if __name__ == "__main__":
    uvicorn.run(app, port=int(sys.argv[1]), log_level="warning")
