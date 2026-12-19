"""UI tour of the family website: builds the site from a throwaway archive,
serves it on this computer through the real Worker (tests/worker_harness.mjs,
with made-up sign-in tokens), and saves a screenshot of each step.

    backend/.venv/Scripts/python backend/ui_tests/site_tour.py [output-folder]

Never touches real data or the Internet. Exits non-zero if any step fails."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps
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
    from app import albums, facematch, importer, metadata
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
        # Spots on the map: three at the lake, the wedding in Albany.
        for pid, spot in zip(ids, [(43.4183, -73.7116), (43.4201, -73.7098), (43.4255, -73.7140)]):
            metadata.apply_edit(conn, [pid], {"place": {"lat": spot[0], "lon": spot[1], "precision": "exact"}})
        metadata.apply_edit(conn, ids[4:6], {"location": "Albany, New York", "people": ["Mom", "Dad"],
                                             "place": {"lat": 42.6526, "lon": -73.7562, "precision": "town"}})
        # Faces found in the porch photo: Grandma and Joe named, one no one has named yet.
        found = [conn.execute("INSERT INTO face_tags (photo_id, bbox_json, embedding_blob, score) VALUES (?, ?, ?, 0.9)",
                              (ids[0], json.dumps([x, 0.25, 0.18, 0.24]), bytes(2048))).lastrowid for x in (0.12, 0.42, 0.7)]
        facematch.name_faces_in(conn, [found[0]], "Grandma")
        facematch.name_faces_in(conn, [found[2]], "Joe")
        album = albums.create(conn, "Lake house summers", "Summers at the lake, 1955–1965.", ids)
        albums.set_people(conn, album, [{"email": "ruth@example.com", "name": "Ruth"},
                                        {"email": "amy@example.com", "name": "Aunt Amy", "role": "editor"}])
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


def tour(page: Page, shots: Path, scans: Path) -> None:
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

    # Every face shows, named or not; a viewer can say who an unnamed one is.
    faces = viewer.locator(".faces .face")
    expect(faces).to_have_count(3)
    expect(faces.nth(0)).to_contain_text("Grandma")
    expect(faces.nth(2)).to_contain_text("Joe")
    viewer.get_by_role("button", name="Who is this? (face 2 from the left)").click()
    viewer.get_by_label("Who is face 2 from the left?").fill("Aunt Ruth")
    viewer.locator(".face-form").get_by_role("button", name="Send").click()
    expect(page.locator(".toast")).to_contain_text("It's been sent")
    expect(faces.nth(1)).to_contain_text("Aunt Ruth? (sent)")
    page.wait_for_timeout(300)
    shot("s03b-face-told")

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

    # Searching: by a name, then by a place, like the app.
    search = page.get_by_role("searchbox", name="Search photos")
    search.fill("grandma")
    expect(page.locator(".tile")).to_have_count(2)
    expect(page.locator(".filterbar .count-text")).to_have_text("2 of 14 photos")
    assert "q=grandma" in page.url
    page.wait_for_timeout(300)
    shot("s05b-search-name")
    search.fill("")
    page.get_by_role("combobox", name="Person").select_option("Joe")
    expect(page.locator(".tile")).to_have_count(3)
    page.get_by_role("button", name="Clear", exact=True).click()
    search.fill("lake george")
    expect(page.locator(".tile")).to_have_count(3)
    search.fill("no such thing")
    expect(page.get_by_text("No photos match")).to_be_visible()
    search.fill("")
    expect(page.locator(".tile")).to_have_count(14)

    # The map: the photos where they were taken, grouped like the app's Map.
    page.get_by_role("button", name="Map").click()
    expect(page.locator(".map-cluster").first).to_be_visible(timeout=15000)
    expect(page.locator(".map-label").first).to_be_visible(timeout=15000)
    expect(page.locator(".map-chip")).to_contain_text("9 photos have no place on the map")
    for stray in ("false", "null", "undefined"):
        expect(page.locator(".filterbar")).not_to_contain_text(stray)
        expect(page.locator(".map-overlay")).not_to_contain_text(stray)
    page.wait_for_timeout(1200)
    shot("s05c-map")
    page.locator(".map-cluster b", has_text="3").click()
    card = page.locator(".map-card")
    expect(card).to_be_visible()
    expect(card.get_by_role("heading")).to_have_text("Lake George")
    shot("s05d-map-card")
    card.get_by_role("button", name="Show all 3").click()
    expect(viewer).to_be_visible()
    expect(viewer.locator(".counter")).to_have_text("1 of 3")
    page.go_back()
    expect(viewer).to_have_count(0)
    assert "view=map" in page.url
    page.get_by_role("button", name="Photos").click()
    expect(page.locator(".tile")).to_have_count(14)

    # Whoever shared the albums sees them all, and can search and map them all at once.
    page.context.add_cookies([{"name": "as", "value": "me@example.com", "url": SITE}])
    page.goto(SITE)
    expect(page.locator(".cover-card")).to_have_count(2)
    page.get_by_role("searchbox", name="Search photos").fill("albany")
    expect(page.locator(".tile")).to_have_count(2)
    # They're in both albums, and show once, under the first.
    expect(page.locator(".group-head h2")).to_have_text(["Lake house summers"])
    page.wait_for_timeout(300)
    shot("s05e-home-search")
    page.locator(".tile-open").first.click()
    expect(viewer.get_by_text("In the album")).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("searchbox", name="Search photos").fill("")
    page.get_by_role("button", name="Map").click()
    expect(page.locator(".map-cluster").first).to_be_visible(timeout=15000)
    page.wait_for_timeout(1200)
    shot("s05f-home-map")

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
    page.keyboard.press("Escape")
    page.goto(SITE + "/albums/lake-house-summers/?view=map")
    expect(page.locator(".map-cluster").first).to_be_visible(timeout=15000)
    page.wait_for_timeout(1200)
    shot("s11-phone-map")

    editing(page, shot, scans)


def editing(page: Page, shot, scans: Path) -> None:
    """An editor changes the album right on the website; a viewer sees it, but can't change it."""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.emulate_media(color_scheme="light")
    page.on("dialog", lambda d: d.accept())
    viewer = page.locator(".viewer")
    page.context.add_cookies([{"name": "as", "value": "amy@example.com", "url": SITE}])
    page.goto(SITE + "/albums/lake-house-summers/")
    expect(page.locator(".tile")).to_have_count(14)
    page.locator(".tile-open").first.click()
    form = viewer.locator(".details.editing")
    expect(form).to_be_visible()
    expect(form.locator("form.ask")).to_have_count(0)

    title = form.get_by_label("Title")
    expect(title).to_have_value("Grandma on the porch")
    expect(form.get_by_label("Story")).to_have_value(re.compile("^Every July we drove up"))
    title.fill("Grandma Rose on the porch")
    title.press("Enter")
    expect(page.locator(".toast")).to_contain_text("Title saved")
    form.get_by_role("button", name="Who is this? (face 2 from the left)").click()
    form.get_by_label("Who is face 2 from the left?").fill("Cousin Bea")
    page.wait_for_timeout(200)
    shot("e00-naming-a-face")
    form.locator(".face-form").get_by_role("button", name="Save").click()
    expect(page.locator(".toast")).to_contain_text("Name saved")
    expect(form.locator(".faces .face").nth(1)).to_contain_text("Cousin Bea")
    expect(form.locator(".chip", has_text="Cousin Bea")).to_be_visible()
    when = form.get_by_label("When")
    when.fill("about 1957")
    when.press("Tab")
    expect(page.locator(".toast")).to_contain_text("Date saved")
    form.get_by_label("Add a person").fill("Uncle Walter")
    form.get_by_role("button", name="Add", exact=True).click()
    expect(form.locator(".chip", has_text="Uncle Walter")).to_be_visible()
    form.get_by_role("button", name="Take Joe off this photo").click()
    expect(form.locator(".chip", has_text="Joe")).to_have_count(0)
    expect(form.locator(".pending-note")).to_be_visible()
    page.wait_for_timeout(300)
    shot("e01-editor-details")

    # Undo takes the last change back.
    page.locator(".toast").get_by_role("button", name="Undo").click()
    expect(page.locator(".toast")).to_have_text("Undone.")
    expect(form.locator(".chip", has_text="Joe")).to_be_visible()

    # The place, picked on the map.
    form.get_by_role("button", name="Move on the Map").click()
    picker = page.locator(".picker")
    expect(picker.locator(".leaflet-container")).to_be_visible(timeout=15000)
    page.wait_for_timeout(600)
    picker.locator(".picker-map").click(position={"x": 300, "y": 200})
    expect(picker.locator(".map-pin")).to_be_visible()
    shot("e02-place-picker")
    picker.get_by_role("button", name="Use This Spot").click()
    expect(picker).to_have_count(0)
    expect(page.locator(".toast")).to_contain_text("Place saved")
    page.keyboard.press("Escape")

    # Taking photos out of the album: choose them in the grid.
    page.get_by_role("button", name="Select").click()
    tiles = page.locator(".tile-open")
    tiles.nth(12).click()
    tiles.nth(13).click()
    expect(page.locator(".pick-count")).to_have_text("2 photos selected")
    page.wait_for_timeout(300)
    shot("e03-select")
    page.get_by_role("button", name="Take Out of Album").click()
    expect(page.locator(".tile")).to_have_count(12)
    expect(page.locator(".toast")).to_contain_text("2 photos taken out")

    # Adding photos: the browser makes the copies everyone sees; HEIC is refused with a way forward.
    heic = scans.parent / "IMG_0001.HEIC"
    heic.write_bytes(b"not readable here")
    photo = sorted(scans.rglob("*.jpg"))[-1]
    page.locator("input[type=file]").set_input_files([str(photo), str(heic)])
    panel = page.locator(".upload-panel")
    expect(panel.get_by_role("strong")).to_have_text("1 of 2 photos added", timeout=20000)
    expect(panel).to_contain_text("can't read HEIC photos yet")
    expect(page.locator(".tile")).to_have_count(13)
    page.wait_for_timeout(400)
    shot("e03b-uploaded")
    panel.get_by_role("button", name="Close").click()
    page.locator(".tile.pending .tile-open").last.click()
    expect(viewer.locator(".pending-note")).to_contain_text("Added here by you")
    viewer.locator(".details.editing").get_by_label("Title").fill("Uncle Walter's new boat")
    viewer.locator(".details.editing").get_by_label("Title").press("Enter")
    expect(page.locator(".toast")).to_contain_text("Title saved")
    page.keyboard.press("Escape")

    # A colorized version, made in another program: it takes the photo's place, and can be taken back.

    with Image.open(photo) as im:
        color = ImageOps.colorize(ImageOps.grayscale(im), "#20304a", "#ffe9c4")
    colorized = scans.parent / "porch colorized.png"
    color.save(colorized)
    page.locator(".tile-open").first.click()
    form = viewer.locator(".details.editing")
    shown = viewer.locator(".viewer-stage > img")
    before = shown.get_attribute("src")
    form.get_by_role("button", name="Add a Restored Version").click()
    box = page.get_by_role("dialog", name="Add a restored version")
    expect(box.get_by_role("button", name="Add This Version")).to_be_disabled()
    box.locator("input[type=file]").set_input_files(str(colorized))
    box.get_by_label("What was done to it").select_option("colorize")
    expect(box.get_by_role("button", name="Add This Version")).to_be_enabled()
    page.wait_for_timeout(300)
    shot("e03c-add-version")
    box.get_by_role("button", name="Add This Version").click()
    expect(page.locator(".toast")).to_contain_text("New version added", timeout=20000)
    expect(form.get_by_text("Colorized version added by you.")).to_be_visible()
    assert "/u/u" in (shown.get_attribute("src") or ""), shown.get_attribute("src")
    viewer.get_by_role("button", name="Before & after").click()
    page.wait_for_timeout(400)
    shot("e03d-version-compare")
    form.get_by_role("button", name="Take It Back").click()
    expect(page.locator(".toast")).to_contain_text("Version taken back")
    expect(shown).to_have_attribute("src", before)
    page.keyboard.press("Escape")

    # Phone: the editor's details under the photo.
    page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(color_scheme="dark")
    page.reload()
    expect(page.locator(".tile")).to_have_count(13)
    page.get_by_role("button", name="Grandma Rose on the porch").click()
    viewer.locator(".details").scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    shot("e04-phone-editor")
    page.keyboard.press("Escape")

    # A viewer sees the changes straight away, but can't make any.
    page.set_viewport_size({"width": 1440, "height": 900})
    page.emulate_media(color_scheme="light")
    page.context.add_cookies([{"name": "as", "value": "ruth@example.com", "url": SITE}])
    page.goto(SITE + "/albums/lake-house-summers/")
    expect(page.locator(".tile")).to_have_count(13)
    expect(page.get_by_role("button", name="Select")).to_have_count(0)
    expect(page.get_by_role("button", name="Add Photos")).to_have_count(0)
    page.locator(".tile-open").first.click()
    expect(viewer.get_by_role("heading", name="Grandma Rose on the porch")).to_be_visible()
    expect(viewer.locator(".details.editing")).to_have_count(0)
    expect(viewer.get_by_text("about 1957")).to_be_visible()
    expect(viewer.locator(".faces .face").nth(1)).to_contain_text("Cousin Bea")
    expect(viewer.locator("form.ask")).to_be_visible()
    shot("e05-viewer-sees-changes")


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
            browser = p.chromium.launch(channel=os.environ.get("UI_TOUR_BROWSER", "msedge"), headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(f"{e}\n{e.stack}"))
            page.on("console", lambda m: m.type == "error" and "404" not in m.text and errors.append(m.text))
            try:
                tour(page, shots, scans)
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
