"""Runs the app for UI tours with a fake Cloudflare, so sharing online can be
clicked through without an account or the Internet:

    python ui_tests/fake_share_server.py PORT

Adds one test-only route, POST /__fake/answer, which leaves an answer from
family in the fake answers inbox (about the first photo of the first album online)."""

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


def leave_answer(a: Answer):
    with state.archive.db() as conn:
        row = conn.execute(
            "SELECT ap.slug, p.uuid FROM album_publish ap JOIN album_photos x ON x.album_id = ap.album_id "
            "JOIN photos p ON p.id = x.photo_id ORDER BY p.sort_date_start IS NULL, p.sort_date_start LIMIT 1"
        ).fetchone()
    (db,) = fake.databases.values()
    db.execute("INSERT INTO answers VALUES (?, ?, ?, ?, ?, ?, ?, ?, '2026-12-20T18:00:00Z')",
               (f"r{len(fake.calls)}", row["slug"], row["uuid"], a.email, a.who, a.when, a.place, a.story))
    db.commit()
    return {"ok": True}


# Ahead of the app's own catch-all route for the web pages.
app.router.routes.insert(0, APIRoute("/__fake/answer", leave_answer, methods=["POST"]))

if __name__ == "__main__":
    uvicorn.run(app, port=int(sys.argv[1]), log_level="warning")
