"""UI tour of albums and sharing online: drives the real app in headless Edge
and saves a screenshot of each step. Run after building the frontend:

    backend/.venv/Scripts/python backend/ui_tests/albums_tour.py [output-folder]

Uses a throwaway archive in a temp folder and a fake Cloudflare; never touches
real data or the Internet. Exits non-zero if any step fails."""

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

from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tour import BACKEND, BASE, PORT, make_scans, remove_tree, wait_for_server  # noqa: E402

H = {"X-Photo-Archive": "1", "Content-Type": "application/json"}


def call(method: str, path: str, body: object | None = None):
    req = urllib.request.Request(BASE + path, method=method, headers=H,
                                 data=json.dumps(body).encode() if body is not None else None)
    return json.load(urllib.request.urlopen(req))


def wait_jobs(timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        jobs = call("GET", "/api/jobs")["jobs"]
        if jobs and all(j["status"] not in ("queued", "running") for j in jobs):
            return
        time.sleep(0.2)
    raise AssertionError("jobs did not finish")


def tour(page: Page, data: Path, scans: Path, shots: Path) -> None:
    shot = lambda name: page.screenshot(path=shots / f"{name}.png")  # noqa: E731
    page.on("dialog", lambda d: d.accept())
    toast = page.locator(".toast")
    sidebar = page.get_by_role("navigation", name="Library")

    call("POST", "/api/archive", {"path": str(data / "Family Archive")})
    call("POST", "/api/imports", {"paths": [str(scans)]})
    wait_jobs()
    ids = [p["id"] for p in call("GET", "/api/photos?sort=date")["photos"]]
    call("PATCH", f"/api/photos/{ids[0]}", {"title": "Lake house porch", "date_text": "summer 1958",
                                            "people": ["Grandma", "Joe"], "location": "Lake George"})

    page.goto(BASE)
    sidebar.locator(".nav-item").filter(has_text="Albums").click()
    expect(page.get_by_text("Make your first album")).to_be_visible()
    shot("a01-albums-empty")

    # Select a few photos and make a new album from them.
    sidebar.locator(".nav-item").filter(has_text="Photos").first.click()
    for i in range(4):
        page.locator(".tile").nth(i).hover()
        page.locator(".tile-check").nth(i).click()
    page.get_by_role("button", name="Add to album").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_label("New album name")).to_be_visible()
    dialog.get_by_label("New album name").fill("Lake house summers")
    shot("a02-add-to-new-album")
    dialog.get_by_role("button", name="Make album").click()
    expect(toast).to_contain_text("Added 4 photos to “Lake house summers”.")

    # Add two more to the same album: it's offered first.
    for i in range(6, 8):
        page.locator(".tile").nth(i).hover()
        page.locator(".tile-check").nth(i).click()
    page.get_by_role("button", name="Add to album").click()
    expect(page.locator(".choice.selected")).to_contain_text("Lake house summers")
    shot("a03-add-to-existing")
    page.get_by_role("dialog").get_by_role("button", name="Add to album").click()
    expect(toast).to_contain_text("Added 2 photos")

    # A second, empty album from the Albums page.
    sidebar.locator(".nav-item").filter(has_text="Albums").click()
    page.get_by_role("listitem").filter(has_text="New album").click()
    page.get_by_role("dialog").get_by_label("Name").fill("Mom and Dad's wedding")
    page.get_by_role("dialog").get_by_label("About this album").fill("June 1952, St. Mary's.")
    page.get_by_role("dialog").get_by_role("button", name="Make album").click()
    expect(page.get_by_text("This album is empty")).to_be_visible()
    shot("a04-empty-album")

    page.get_by_role("button", name="All albums").click()
    expect(page.locator(".cover-card")).to_have_count(3)
    page.wait_for_timeout(300)
    shot("a05-albums")

    # Inside an album: grid, cover, remove.
    page.get_by_role("listitem").filter(has_text="Lake house summers").click()
    expect(page.locator(".filterbar .count-text")).to_have_text("6 photos")
    shot("a06-album")
    page.locator(".tile").nth(2).hover()
    page.locator(".tile-check").nth(2).click()
    expect(page.get_by_role("button", name="Use as cover")).to_be_visible()
    shot("a07-album-selected")
    page.get_by_role("button", name="Use as cover").click()
    expect(toast).to_contain_text("is now the cover")
    page.locator(".tile").nth(5).hover()
    page.locator(".tile-check").nth(5).click()
    page.get_by_role("button", name="Remove from album").click()
    expect(page.locator(".filterbar .count-text")).to_have_text("5 photos")

    # Open a photo from the album: the viewer goes back to the album.
    page.locator(".tile").first.click()
    expect(page.locator(".viewer")).to_be_visible()
    shot("a08-album-viewer")
    page.keyboard.press("Escape")

    # Rename, then delete the empty album.
    page.get_by_role("button", name="Album options").click()
    page.get_by_role("menuitem", name="Rename…").click()
    page.get_by_role("dialog").get_by_label("Name").fill("Summers at the lake")
    page.get_by_role("dialog").get_by_role("button", name="Save").click()
    expect(page.locator("h1.album-title")).to_have_text("Summers at the lake")

    page.get_by_role("button", name="All albums").click()
    page.get_by_role("listitem").filter(has_text="wedding").click()
    page.get_by_role("button", name="Album options").click()
    page.get_by_role("menuitem", name="Delete album…").click()
    expect(toast).to_contain_text("Deleted the album")
    expect(page.locator(".cover-card")).to_have_count(2)

    page.evaluate("document.documentElement.dataset.theme = 'dark'")
    page.wait_for_timeout(200)
    shot("a09-albums-dark")


def main() -> int:
    shots = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / "photo-archive-albums-tour"
    if shots.exists():
        shutil.rmtree(shots)
    shots.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="photo-archive-albums-"))
    data, scans = work / "data", work / "scans"
    data.mkdir()
    make_scans(scans)
    env = dict(
        os.environ,
        PHOTO_ARCHIVE_DATA_DIR=str(work / "appdata"),
        PHOTO_ARCHIVE_DEFAULT_ROOT=str(work / "default-location"),
        PHOTO_ARCHIVE_AI_DIR=str(work / "ai"),
        PHOTO_ARCHIVE_FAKE_GPU="nvidia:Test Card:12",
        PHOTO_ARCHIVE_FAKE_RAM_GB="64",
    )
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)],
        cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    errors: list[str] = []
    try:
        wait_for_server()
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(f"{e}\n{e.stack}"))
            page.on("response", lambda r: r.status == 404 and errors.append(f"404: {r.url}"))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            try:
                tour(page, data, scans, shots)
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
    print(f"Albums tour passed. Screenshots: {shots}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
