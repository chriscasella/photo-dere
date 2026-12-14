"""UI tour of the family website: builds the site from a throwaway archive,
serves it on this computer through the real Worker (tests/worker_harness.mjs,
with made-up sign-in tokens), and saves a screenshot of each step.

    backend/.venv/Scripts/python backend/ui_tests/site_tour.py [output-folder]

Never touches real data or the Internet. Exits non-zero if any step fails."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import Image, ImageEnhance
from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tour import BACKEND, make_scans, remove_tree  # noqa: E402

SITE_PORT = 8797
SITE = f"http://127.0.0.1:{SITE_PORT}"
DETAILS = [
    ("Grandma on the porch", "summer 1958", ["Grandma", "Joe"], "Lake George", "Every July we drove up to the lake house. "
     "Grandma sat on this porch every evening and waved at the boats."),
    ("Fishing off the dock", "July 1959", ["Joe"], "Lake George", ""),
    ("The whole family", "circa 1961", ["Grandma", "Joe", "Ruth", "Walter"], "Lake George", "Taken by a neighbor."),
    ("", "1960s", [], "", ""),
]


def build_site(work: Path, scans: Path) -> tuple[Path, Path]:
    os.environ.update(PHOTO_ARCHIVE_DATA_DIR=str(work / "appdata"), PHOTO_ARCHIVE_AI_DIR=str(work / "ai"))
    sys.path.insert(0, str(BACKEND))
    from app import albums, importer, metadata
    from app.archive import open_or_create
    from app.share import site as S

    archive = open_or_create(work / "Family Archive")
    files = sorted(p for p in scans.rglob("*.jpg"))[:14]
    for f in files:
        importer.import_file(archive, f)
    with archive.db() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM photos ORDER BY id")]
        for pid, (title, date, people, place, story) in zip(ids, DETAILS):
            metadata.apply_edit(conn, [pid], {"title": title, "date_text": date, "people": people,
                                              "location": place, "description": story})
        album = albums.create(conn, "Lake house summers", "Summers at the lake, 1955–1965.", ids)
        albums.set_people(conn, album, [{"email": "ruth@example.com", "name": "Ruth"}])
        other = albums.create(conn, "Mom and Dad's wedding", "", ids[4:7])
        albums.set_people(conn, other, [{"email": "joe@example.com"}])
        # An AI-colorized version of the first photo, shown in the album: before and after.
        row = conn.execute("SELECT * FROM photos WHERE id = ?", (ids[0],)).fetchone()
        rel = "derivatives/tour/color.jpg"
        archive.path(rel).parent.mkdir(parents=True, exist_ok=True)
        with Image.open(archive.path(row["original_path"])) as im:
            ImageEnhance.Color(im.convert("RGB")).enhance(2.5).save(archive.path(rel), quality=90)
        cur = conn.execute("INSERT INTO derivatives (photo_id, file_path, operation_type, is_ai_generated, model_name) "
                           "VALUES (?, ?, 'colorize', 1, 'DDColor')", (ids[0], rel))
        conn.execute("UPDATE photos SET primary_derivative_id = ? WHERE id = ?", (cur.lastrowid, ids[0]))
        for a, slug in ((album, "lake-house-summers"), (other, "wedding")):
            conn.execute("INSERT INTO album_publish (album_id, slug, secret) VALUES (?, ?, ?)", (a, slug, S.new_secret()))
    site = S.build(archive, "The Family Photos")
    out = work / "site"
    S.write_to(site, out)
    acl = work / "acl.json"
    acl.write_text(json.dumps(site.acl(["me@example.com"])), encoding="utf-8")
    return out, acl


def wait_for_site() -> None:
    for _ in range(100):
        try:
            urllib.request.urlopen(SITE + "/assets/site.css")
            return
        except urllib.error.HTTPError:
            return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("site did not start")


def tour(page: Page, shots: Path) -> None:
    shot = lambda name: page.screenshot(path=shots / f"{name}.png")  # noqa: E731
    page.context.add_cookies([{"name": "as", "value": "ruth@example.com", "url": SITE}])

    page.goto(SITE)
    expect(page.get_by_role("heading", name="Albums")).to_be_visible()
    expect(page.locator(".cover-card")).to_have_count(1)  # Ruth sees only her album
    expect(page.locator(".who")).to_have_text("ruth@example.com")
    page.wait_for_timeout(300)
    shot("s01-home")

    page.locator(".cover-card").first.click()
    expect(page.get_by_role("heading", name="Lake house summers")).to_be_visible()
    expect(page.locator(".tile")).to_have_count(14)
    page.wait_for_timeout(400)
    shot("s02-album")

    page.locator(".tile-open").first.click()
    viewer = page.locator(".viewer")
    expect(viewer).to_be_visible()
    expect(viewer.get_by_role("heading", name="Grandma on the porch")).to_be_visible()
    expect(viewer.locator(".ai-note")).to_contain_text("colorized by a computer")
    page.wait_for_timeout(400)
    shot("s03-viewer")

    viewer.get_by_role("button", name="Before & after").click()
    expect(viewer.locator(".compare-frame")).to_be_visible()
    page.wait_for_timeout(300)
    shot("s04-compare")
    viewer.get_by_role("button", name="Done comparing").click()

    page.keyboard.press("ArrowRight")
    expect(viewer.locator(".counter")).to_have_text("2 of 14")
    assert "#photo=" in page.url
    form = viewer.locator("form.ask")
    form.get_by_label("Who's in it?").fill("Left to right: Grandma, Uncle Joe, me and Walter")
    form.get_by_label("A story or memory").fill("This was the day the boat engine caught fire.")
    form.get_by_role("button", name="Send").click()
    expect(form.locator('[role="status"]')).to_have_text("Thank you! It's been sent.")
    shot("s05-answer-sent")

    page.go_back()  # the browser's Back closes the photo
    expect(viewer).to_have_count(0)
    expect(page.locator(".grid-inner")).to_be_visible()

    # Someone the album isn't shared with gets a polite "not here".
    page.context.add_cookies([{"name": "as", "value": "stranger@example.com", "url": SITE}])
    page.goto(SITE + "/albums/lake-house-summers/")
    expect(page.get_by_text("This album isn't here")).to_be_visible()
    shot("s06-not-shared")
    page.goto(SITE)
    expect(page.get_by_text("No albums for you yet")).to_be_visible()
    shot("s07-no-albums")

    # Phone, dark mode.
    page.context.add_cookies([{"name": "as", "value": "ruth@example.com", "url": SITE}])
    page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(color_scheme="dark")
    page.goto(SITE + "/albums/lake-house-summers/")
    expect(page.locator(".tile")).to_have_count(14)
    page.wait_for_timeout(400)
    shot("s08-phone-album")
    page.get_by_role("button", name="The whole family").click()
    expect(viewer.get_by_role("heading", name="The whole family")).to_be_visible()
    page.wait_for_timeout(300)
    shot("s09-phone-viewer")
    viewer.locator(".details").scroll_into_view_if_needed()
    page.mouse.wheel(0, 700)
    page.wait_for_timeout(300)
    shot("s10-phone-details")


def main() -> int:
    shots = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / "photo-archive-site-tour"
    if shots.exists():
        shutil.rmtree(shots)
    shots.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="photo-archive-site-"))
    scans = work / "scans"
    make_scans(scans)
    folder, acl = build_site(work, scans)
    server = subprocess.Popen(["node", str(BACKEND / "tests" / "worker_harness.mjs"), str(folder), str(SITE_PORT), str(acl)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    errors: list[str] = []
    try:
        wait_for_site()
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(f"{e}\n{e.stack}"))
            page.on("console", lambda m: m.type == "error" and "404" not in m.text and errors.append(m.text))
            try:
                tour(page, shots)
            except Exception:
                page.screenshot(path=shots / "FAILED.png")
                raise
            finally:
                browser.close()
    finally:
        server.terminate()
        server.wait(10)
        remove_tree(work)
    if errors:
        print("Browser errors:", *errors, sep="\n  ")
        return 1
    print(f"Site tour passed. Screenshots: {shots}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
