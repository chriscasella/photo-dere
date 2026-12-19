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

    # Sharing online: not set up yet, so the album offers to set it up.
    page.get_by_role("listitem").filter(has_text="Summers at the lake").click()
    page.get_by_role("button", name="Share online…").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("button", name="Set Up Sharing…")).to_be_visible()
    shot("a09-share-not-set-up")
    dialog.get_by_role("button", name="Set Up Sharing…").click()
    settings = page.get_by_role("dialog", name="Settings")
    section = settings.locator(".share-settings")
    section.scroll_into_view_if_needed()
    expect(section.get_by_text("Make a free Cloudflare account.")).to_be_visible()
    section.get_by_label("Cloudflare token").fill("t" * 40)
    section.get_by_label("Website name").fill("Casella Family Photos")
    section.get_by_label("Your email address").fill("dad@example.com")
    section.scroll_into_view_if_needed()
    shot("a10-share-setup")
    call("POST", "/__fake/r2", {"state": "not_enabled"})  # a new Cloudflare account, R2 not turned on
    section.get_by_role("button", name="Connect to Cloudflare").click()
    expect(section.get_by_text("The family website is ready.")).to_be_visible(timeout=30000)
    section.scroll_into_view_if_needed()
    shot("a11-share-connected")
    uploads = section.locator(".uploads-card")
    expect(uploads.get_by_text("R2 isn't turned on in this Cloudflare account yet.")).to_be_visible()
    uploads.scroll_into_view_if_needed()
    shot("a11b-share-r2-steps")
    call("POST", "/__fake/r2", {"state": "ok"})  # they turned it on
    uploads.get_by_role("button", name="Check Again").click()
    expect(uploads.get_by_text("Anything left behind is deleted after 30 days.", exact=False)).to_be_visible(timeout=30000)
    uploads.scroll_into_view_if_needed()
    shot("a11c-share-r2-ready")
    settings.get_by_role("button", name="Done").click()

    # Share the album with two people, with a consent step before anything uploads.
    page.get_by_role("button", name="Share online…").click()
    dialog = page.get_by_role("dialog", name="Share “Summers at the lake” online")
    dialog.get_by_label("Name").fill("Aunt Amy")
    dialog.get_by_label("Email address").fill("amy@example.com")
    dialog.get_by_label("What they can do").select_option("editor")
    dialog.get_by_role("button", name="Add", exact=True).click()
    dialog.get_by_label("Email address").fill("bob@example.com")
    dialog.get_by_label("Email address").press("Enter")
    expect(dialog.locator(".people-list li")).to_have_count(2)
    shot("a12-share-people")
    dialog.get_by_role("button", name="Put Online…").click()
    confirm = page.get_by_role("alertdialog")
    expect(confirm).to_contain_text("Upload to the family website?")
    expect(confirm).to_contain_text("Aunt Amy (amy@example.com)")
    shot("a13-share-consent")
    confirm.get_by_role("button", name="Upload and Share").click()
    expect(dialog.get_by_text("The album is online.")).to_be_visible(timeout=30000)
    expect(dialog.locator(".share-state")).to_contain_text("Online and up to date")
    expect(dialog.get_by_role("button", name="Copy Link")).to_be_visible()
    shot("a14-share-online")
    dialog.get_by_role("button", name="Close").click()
    expect(page.get_by_role("button", name="Shared online")).to_be_visible()

    page.get_by_role("button", name="All albums").click()
    expect(page.locator(".album-badge")).to_have_count(1)
    expect(page.locator(".cover-card").filter(has_text="Summers at the lake")).to_contain_text("Shared with 2")

    # Family answer on the website; the app fetches it when asked.
    call("POST", "/__fake/answer", {"who": "Grandma and Uncle Joe", "when": "summer 1958", "place": "Lake George",
                                    "story": "Grandpa built that porch himself the year before."})
    page.get_by_role("button", name="Answers from family").click()
    answers = page.get_by_role("dialog", name="Answers from family")
    expect(answers.get_by_text("No answers waiting.")).to_be_visible()
    answers.get_by_role("button", name="Check for answers").click()
    expect(answers.get_by_text("1 new answer.")).to_be_visible()
    expect(answers.locator(".answer-card")).to_have_count(1)
    shot("a15-answers")
    answers.get_by_role("button", name="Add names").click()
    answers.get_by_role("button", name="Add to story").click()
    expect(answers.get_by_text("Added")).to_have_count(2)
    shot("a16-answers-used")
    answers.get_by_role("button", name="Done", exact=True).click()
    expect(answers.locator(".answer-card")).to_have_count(0)
    answers.get_by_role("button", name="Close").click()
    first = call("GET", f"/api/photos/{ids[0]}")
    assert "Uncle Joe" in first["people"], first["people"]
    assert first["description"].endswith("— Aunt Amy"), first["description"]

    # Aunt Amy can edit, so she changed things on the website: a title (goes
    # straight in) and the story, which was also changed here since she looked.
    call("POST", "/__fake/edit", {"field": "title", "value": "The porch at Lake George", "base": first["title"]})
    call("POST", "/__fake/edit", {"field": "description", "value": "Grandpa's porch, summer 1958.", "base": ""})
    page.get_by_role("button", name="Changes from the website").click()
    changes = page.get_by_role("dialog", name="Changes from the website")
    sync = changes.get_by_role("button", name="Sync Now")
    expect(sync).to_be_enabled(timeout=30000)
    sync.click()
    expect(changes.locator(".answer-card")).to_have_count(1, timeout=30000)
    expect(changes.locator(".answer-card")).to_contain_text("changed the story, but it was also changed here.")
    expect(sync).to_be_enabled(timeout=30000)
    shot("a16b-web-changes")
    changes.get_by_role("button", name="Keep Archive's").click()
    expect(changes.get_by_text("Nothing to decide.", exact=False)).to_be_visible()
    shot("a16c-web-changes-done")
    changes.get_by_role("button", name="Close").click()
    first = call("GET", f"/api/photos/{ids[0]}")
    assert first["title"] == "The porch at Lake George", first["title"]
    assert first["description"].endswith("— Aunt Amy"), first["description"]

    shared_with_me(page, shot)

    page.evaluate("document.documentElement.dataset.theme = 'dark'")
    page.wait_for_timeout(200)
    shot("a17-albums-dark")
    page.get_by_role("listitem").filter(has_text="Summers at the lake").click()
    page.get_by_role("button", name="Shared online").click()
    page.wait_for_timeout(200)
    shot("a18-share-dark")


def shared_with_me(page: Page, shot) -> None:
    """Dad's album, from this computer: copy a photo, edit it here, send the version back."""
    page.evaluate("""window.pywebview = {api: {family_sign_in: async () => (await fetch('/__fake/sign-in',
        {method: 'POST', headers: {'X-Photo-Archive': '1'}})).json()}}""")
    page.get_by_role("button", name="Shared with me").click()
    dialog = page.get_by_role("dialog", name="Shared with me")
    dialog.get_by_label("Link from the invitation").fill("https://family-photos-dad.example.workers.dev/albums/lake/")
    shot("j01-sign-in")
    dialog.get_by_role("button", name="Sign In…").click()
    expect(dialog.get_by_text("Signed in as chris@example.com")).to_be_visible()
    expect(dialog.get_by_role("button", name="Lake house")).to_be_visible()
    page.wait_for_timeout(300)
    shot("j02-shared-albums")
    dialog.get_by_role("button", name="Lake house").click()
    dialog = page.get_by_role("dialog", name="Lake house")
    dialog.get_by_role("button", name="The dock").click()
    page.wait_for_timeout(300)
    shot("j03-choose")
    dialog.get_by_role("button", name="Copy 1 photo").click()
    expect(dialog.get_by_text("1 photo copied into your archive.")).to_be_visible(timeout=20000)
    expect(dialog.get_by_text("In your archive", exact=True)).to_be_visible()
    shot("j04-copied")
    dialog.get_by_role("button", name="Open the Album").click()
    expect(page.locator("h1.album-title")).to_have_text("Lake house")

    copy = next(p for p in call("GET", "/api/photos")["photos"] if p["title"] == "The dock")
    job = call("POST", f"/api/photos/{copy['id']}/edits", {"base": 0, "params": {"auto_levels": True}})["job_id"]
    for _ in range(100):
        done = next(j for j in call("GET", "/api/jobs")["jobs"] if j["id"] == job)
        if done["status"] not in ("queued", "running"):
            break
        time.sleep(0.1)
    assert done["status"] == "done", done
    page.locator(".tile-open").first.click()
    viewer = page.locator(".viewer")
    expect(viewer.get_by_role("radio", name="Edited")).to_be_visible()
    viewer.get_by_role("button", name="More actions").click()
    page.get_by_role("menuitem", name="Send to a family album…").click()
    send = page.get_by_role("dialog", name="Send to a family album")
    expect(send.get_by_role("radio", name="As a new version of the same photo")).to_be_checked()
    page.wait_for_timeout(300)
    shot("j05-send")
    send.get_by_role("button", name="Send", exact=True).click()
    expect(send.get_by_text("Sent. Everyone the album is shared with")).to_be_visible(timeout=20000)
    shot("j06-sent")
    send.get_by_role("button", name="Done").click()
    page.keyboard.press("Escape")
    expect(viewer).to_have_count(0)
    page.get_by_role("button", name="All albums").click()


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
        [sys.executable, str(Path(__file__).with_name("fake_share_server.py")), str(PORT)],
        cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    errors: list[str] = []
    try:
        wait_for_server()
        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.environ.get("UI_TOUR_BROWSER", "msedge"), headless=True)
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
