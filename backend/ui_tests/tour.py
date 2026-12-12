"""End-to-end UI tour: drives the real app in headless Edge and saves a
screenshot of each step. Run after building the frontend:

    backend/.venv/Scripts/python backend/ui_tests/tour.py [output-folder]

Uses a throwaway archive in a temp folder; never touches real data.
Exits non-zero if any step fails."""

from __future__ import annotations

import json
import re
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from playwright.sync_api import Page, expect, sync_playwright

BACKEND = Path(__file__).resolve().parents[1]
REAL_MODELS = BACKEND.parent / "models"
sys.path.insert(0, str(BACKEND))
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"


def make_scans(folder: Path) -> None:
    """Sample 'scans': faded sepia prints, one placed crooked on the scanner."""
    (folder / "Box 1").mkdir(parents=True)
    rng = np.random.default_rng(7)
    for i in range(24):
        w, h = (900, 640) if i % 3 else (640, 860)
        y, x = np.mgrid[0:h, 0:w]
        base = 0.5 + 0.25 * np.sin(x / (60 + i * 3)) * np.cos(y / (80 + i * 2))
        base += rng.normal(0, 0.03, (h, w))
        sepia = np.stack([base * 0.55 + 0.38, base * 0.45 + 0.36, base * 0.30 + 0.33], axis=-1)  # faded, low contrast
        img = Image.fromarray((np.clip(sepia, 0, 1) * 255).astype(np.uint8))
        d = ImageDraw.Draw(img)
        d.ellipse((w * 0.35, h * 0.25, w * 0.6, h * 0.6), fill=(120, 95, 70))
        d.rectangle((w * 0.3, h * 0.6, w * 0.65, h * 0.95), fill=(110, 88, 66))
        img = img.filter(ImageFilter.GaussianBlur(1))
        img.save(folder / ("Box 1" if i % 2 else "") / f"scan_{i:03}.jpg", quality=88)

    # A print lying 4° off-square on a white scanner bed.
    bed = Image.new("RGB", (1100, 900), (246, 246, 244))
    print_ = Image.new("RGB", (760, 560), (250, 247, 238))
    ImageDraw.Draw(print_).rectangle((30, 30, 730, 470), fill=(150, 120, 90))
    ImageDraw.Draw(print_).line((30, 300, 730, 300), fill=(90, 70, 50), width=8)
    print_ = print_.rotate(4, expand=True, fillcolor=(246, 246, 244), resample=Image.Resampling.BICUBIC)
    bed.paste(print_, ((1100 - print_.width) // 2, (900 - print_.height) // 2))
    bed.save(folder / "zz_crooked.jpg", quality=92)


def wait_for_server() -> None:
    for _ in range(200):
        try:
            urllib.request.urlopen(f"{BASE}/api/health")
            return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("server did not start")


def api(path: str):
    return json.load(urllib.request.urlopen(BASE + path))


def drag(page: Page, selector: str, dx: float, dy: float) -> None:
    box = page.locator(selector).bounding_box()
    assert box
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx / 2, y + dy / 2, steps=5)
    page.mouse.move(x + dx, y + dy, steps=5)
    page.mouse.up()


COMPARE_GEOMETRY = """() => {
  const box = (e) => { const b = e.getBoundingClientRect(); return { x: b.x, y: b.y, w: b.width, h: b.height, bottom: b.bottom }; };
  const one = (s) => { const e = document.querySelector(s); return e ? box(e) : null; };
  return {
    stage: one('.viewer-stage'), bar: one('.version-bar'), slider: !!document.querySelector('.compare-frame'),
    imgs: [...document.querySelectorAll('.compare-area img')].map((i) => ({ ...box(i), ratio: i.naturalWidth / i.naturalHeight })),
  };
}"""

# The window size in the screenshot where the slider pictures came out different sizes.
SMALL_WINDOW = {"width": 1266, "height": 780}


def assert_compare_fits(page: Page) -> None:
    """Both pictures are inside the stage, undistorted, clear of the version
    strip, and (for the slider) exactly on top of each other."""
    page.wait_for_function("[...document.querySelectorAll('.compare-area img')].every(i => i.complete && i.naturalWidth)")
    page.wait_for_timeout(150)  # let the size measurement settle
    g = page.evaluate(COMPARE_GEOMETRY)
    stage, bar, imgs = g["stage"], g["bar"], g["imgs"]
    assert len(imgs) == 2, g
    for im in imgs:
        assert im["y"] >= stage["y"] - 1 and im["bottom"] <= stage["bottom"] + 1, ("outside the stage", g)
        assert bar is None or im["bottom"] <= bar["y"] + 1, ("over the version strip", g)
        assert abs(im["w"] / im["h"] - im["ratio"]) < 0.02, ("squashed", g)
        assert im["h"] > 200, ("too small", g)
    if g["slider"]:
        a, b = imgs
        assert all(abs(a[k] - b[k]) < 1 for k in ("x", "y", "w", "h")), ("slider pictures differ", g)


def tour(page: Page, data: Path, scans: Path, shots: Path) -> None:
    shot = lambda name: page.screenshot(path=shots / f"{name}.png")  # noqa: E731
    answers: list[str] = []
    page.on("dialog", lambda d: d.accept(answers.pop(0)) if d.type == "prompt" else d.accept())

    # --- Setup & import -------------------------------------------------------
    page.goto(BASE)
    expect(page.get_by_text("Welcome to Family Photo Archive")).to_be_visible()
    shot("01-setup")
    answers.append(str(data))
    page.get_by_role("button", name="Choose a Different Place…").click()
    # The folder picker answers asynchronously: only create once the chosen place is shown.
    expect(page.locator(".path-box")).to_have_text(str(data / "Family Archive"), timeout=10_000)
    page.get_by_role("button", name="Create My Archive").click()
    expect(page.get_by_text("Let's add your first photos")).to_be_visible()
    assert api("/api/state")["archive"]["root"] == str(data / "Family Archive")
    answers.append(str(scans))
    page.get_by_role("button", name="Add a Folder of Photos…").click()
    expect(page.get_by_text("Added 25 photos.")).to_be_visible(timeout=60_000)
    page.wait_for_timeout(500)
    shot("02-imported")
    page.get_by_role("button", name="OK", exact=True).click()

    # --- Details ----------------------------------------------------------------
    page.locator(".tile").first.click()
    page.get_by_label("Title").fill("Grandpa's first car")
    page.get_by_label("When was it taken?").fill("summer 54")
    expect(page.get_by_text("Understood as: Sometime between June 1954 and August 1954")).to_be_visible()
    page.get_by_label("Where?").click()
    people = page.get_by_role("combobox", name="People in this photo")
    people.fill("Grandpa Joe")
    people.press("Enter")
    people.fill("Aunt Mary")
    people.press("Enter")
    page.get_by_label("The story").fill("He drove it home from the dealer and honked the whole way.")
    page.get_by_label("Title").click()
    expect(page.get_by_text("✓ Saved")).to_be_visible()
    page.wait_for_timeout(300)
    assert api("/api/photos/1")["people"] == ["Grandpa Joe", "Aunt Mary"]
    assert api("/api/photos/1")["date_text"] == "Summer 1954"
    shot("03-details")

    # --- Edit: turn, fix fading, brighten, crop, save --------------------------
    page.get_by_role("button", name="✎ Edit Photo").click()
    expect(page.get_by_text("Editing: Grandpa's first car")).to_be_visible()
    page.get_by_role("button", name="⟳ Turn Right").click()
    page.get_by_text("Fix faded colors").click()
    page.get_by_label("Brightness").focus()
    for _ in range(15):
        page.keyboard.press("ArrowRight")
    page.get_by_role("button", name="Crop Photo").click()
    expect(page.locator(".crop-rect")).to_be_visible()
    page.wait_for_timeout(400)
    drag(page, ".crop-handle.se", -120, -160)
    drag(page, ".crop-handle.nw", 40, 60)
    shot("04-cropping")
    page.get_by_role("button", name="Done Cropping").click()
    expect(page.locator(".editor-loading")).to_be_hidden(timeout=10_000)
    shot("05-editor")
    page.get_by_role("button", name="Save as New Version").click()
    expect(page.locator(".version-message")).to_contain_text("Saved as a new version", timeout=60_000)
    versions = api("/api/photos/1/versions")["versions"]
    assert [v["kind"] for v in versions] == ["original", "edit"], versions
    edit = versions[1]
    assert edit["shown"] and edit["params"]["rotate"] == 90 and edit["params"]["auto_levels"]
    assert edit["params"]["brightness"] == 15 and edit["params"]["crop"], edit["params"]
    assert edit["height"] > edit["width"] or edit["params"]["crop"]  # turned
    page.wait_for_timeout(400)
    shot("06-new-version")

    # --- Compare & switch back -------------------------------------------------
    page.get_by_role("button", name="Compare with Original").click()
    # The edit turned and cropped the photo, so "before" is drawn with the same
    # framing and the two pictures line up exactly under the slider.
    expect(page.locator(".compare-slider")).to_be_visible()
    before, after = page.locator(".compare-before"), page.locator(".compare-frame img").first
    expect(before).to_have_attribute("src", re.compile(r"/render\?"))
    page.wait_for_function("[...document.querySelectorAll('.compare-frame img')].every(i => i.complete && i.naturalWidth)")
    nat = page.evaluate("[...document.querySelectorAll('.compare-frame img')].map(i => i.naturalWidth / i.naturalHeight)")
    assert abs(nat[0] - nat[1]) < 0.01, nat  # same proportions
    bb, ab = before.bounding_box(), after.bounding_box()
    assert abs(bb["width"] - ab["width"]) < 1 and abs(bb["height"] - ab["height"]) < 1, (bb, ab)
    assert_compare_fits(page)
    page.set_viewport_size(SMALL_WINDOW)
    assert_compare_fits(page)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_timeout(400)
    shot("07-compare")
    page.get_by_role("button", name="Stop Comparing").click()
    page.get_by_role("listitem").filter(has_text="Original scan").click()
    page.get_by_role("button", name="Show the Original in the Album").click()
    expect(page.locator(".version-message")).to_have_text("The original scan is now shown in the album.")
    assert api("/api/photos/1/versions")["versions"][0]["shown"]
    page.get_by_role("listitem").filter(has_text="Edited").click()
    page.get_by_role("button", name="Show This Version in the Album").click()

    # --- Refine the edit: settings carry over -----------------------------------
    page.get_by_role("button", name="✎ Edit Photo").click()
    expect(page.get_by_label("Fix faded colors")).to_be_checked()
    expect(page.get_by_role("button", name="Save as New Version")).to_be_disabled()  # nothing changed yet
    page.get_by_role("button", name="Cancel").click()

    # --- Colorize the edited version (fake model unless the real one is present)
    edit_id = api("/api/photos/1/versions")["versions"][1]["id"]
    page.get_by_role("button", name="🎨 Add Color").click()
    dialog = page.get_by_role("dialog", name="Add Color with AI")
    expect(dialog.get_by_role("radio", name="Natural")).to_be_checked()
    expect(dialog.get_by_text("already has color")).to_be_hidden()  # sepia counts as black and white
    dialog.get_by_role("radio", name="Strong").click()
    shot("08-colorize-dialog")
    dialog.get_by_role("button", name="Add Color").click()
    expect(page.locator(".version-message")).to_contain_text("AI-colored version", timeout=180_000)
    expect(page.locator(".compare-side, .compare-slider")).to_be_visible()
    assert_compare_fits(page)
    page.set_viewport_size(SMALL_WINDOW)
    assert_compare_fits(page)
    shot("09b-colorized-small-window")
    page.set_viewport_size({"width": 1440, "height": 900})
    versions = api("/api/photos/1/versions")["versions"]
    assert [v["kind"] for v in versions] == ["original", "edit", "colorize"], versions
    col = versions[2]
    assert col["is_ai"] and not col["shown"] and col["base"] == edit_id, col
    assert col["params"] == {"model": "ddcolor_modelscope", "strength": 1.3}, col
    expect(page.get_by_role("listitem").filter(has_text="Colorized").locator(".ai-badge")).to_be_visible()
    page.wait_for_timeout(500)
    shot("09-colorized")
    page.get_by_role("button", name="Stop Comparing").click()

    # --- Auto straighten on the crooked scan ------------------------------------
    page.keyboard.press("Escape")
    expect(page.locator(".viewer")).to_be_hidden()
    page.locator('.tile[title="zz_crooked.jpg"]').click()
    page.get_by_role("button", name="✎ Edit Photo").click()
    page.get_by_role("button", name="Straighten Automatically").click()
    expect(page.get_by_text("Turned")).to_be_visible(timeout=15_000)
    angle = float(page.get_by_label("Tilt").input_value())
    assert 3.4 <= abs(angle) <= 4.6, angle
    page.wait_for_timeout(600)
    shot("10-straightened")
    page.get_by_role("button", name="Cancel").click()  # discards: confirm() auto-accepted
    page.keyboard.press("Escape")

    # --- Bulk edit, search, undo -------------------------------------------------
    page.get_by_role("button", name="Select Photos").click()
    tiles = page.locator(".tile")
    tiles.nth(1).click()
    tiles.nth(3).click(modifiers=["Shift"])
    expect(page.get_by_text("3 selected")).to_be_visible()
    page.get_by_role("button", name="Edit Selected…").click()
    page.get_by_label("Set the date to").fill("1940s")
    bulk_people = page.get_by_role("combobox", name="People to add")
    bulk_people.press_sequentially("gra")  # names used before are offered; Tab picks the first
    expect(page.get_by_role("listbox").get_by_role("option", name="Grandpa Joe")).to_be_visible()
    bulk_people.press("Tab")
    expect(page.get_by_role("dialog").locator(".chip", has_text="Grandpa Joe")).to_be_visible()
    expect(bulk_people).to_have_value("")
    page.get_by_role("button", name="Apply to 3 Photos").click()
    expect(page.get_by_text("Updated 3 photos.")).to_be_visible()
    page.get_by_label("Search photos").fill("grandpa")
    expect(page.get_by_text("Showing 4 of 25 photos")).to_be_visible()
    shot("11-search")
    page.get_by_role("button", name="Clear Search").first.click()
    page.locator(".btn.undo").click()
    expect(page.get_by_text("Undone: date and people on 3 photos")).to_be_visible()
    shot("12-undone")

    # --- Backup to a "USB drive", check for damage ------------------------------
    usb = data.parent / "USB"
    usb.mkdir()
    page.get_by_role("button", name="⚠ Not Backed Up").click()
    safety = page.get_by_role("dialog", name="Backup & Safety")
    answers.append(str(usb))
    safety.get_by_role("button", name="Choose Where to Back Up…").click()
    expect(safety.get_by_text("Backup complete.")).to_be_visible(timeout=60_000)
    expect(safety.get_by_text("Last backup: today")).to_be_visible()
    backup_root = usb / "Family Photo Archive Backup"
    assert (backup_root / "backup-info.json").is_file()
    assert len([p for p in (backup_root / "originals").rglob("*.jpg")]) == 25
    safety.get_by_role("button", name="Check Photos for Damage").click()
    expect(safety.get_by_text("All 25 original scans are exactly as they were imported.")).to_be_visible(timeout=60_000)
    shot("13-backup")
    safety.get_by_role("button", name="Close").click()
    expect(page.get_by_role("button", name="✓ Backed Up today")).to_be_visible()

    # --- Export two photos ---------------------------------------------------------
    out = data.parent / "For the cousins"
    page.get_by_role("button", name="Select Photos").click()
    page.locator(".tile").nth(0).click()
    page.locator(".tile").nth(1).click()
    page.get_by_role("button", name="Export Selected…").click()
    exp = page.get_by_role("dialog", name="Export 2 Photos")
    answers.append(str(out))
    exp.get_by_role("button", name="Choose a Folder…").click()
    expect(exp.locator(".path-box")).to_have_text(str(out))
    shot("14-export")
    exp.get_by_role("button", name="Export 2 Photos").click()
    expect(page.get_by_text("Exported 2 photos.")).to_be_visible(timeout=60_000)
    exported = sorted(p.name for p in out.iterdir())
    assert len(exported) == 2 and all(n.endswith(".jpg") for n in exported), exported
    page.get_by_role("button", name="Done Selecting").click()

    # --- Restore everything from the backup into a new folder -----------------------
    page.get_by_role("button", name="✓ Backed Up today").click()
    page.get_by_role("dialog", name="Backup & Safety").get_by_role("button", name="Restore from a Backup…").click()
    rest = page.get_by_role("dialog", name="Restore from a Backup")
    answers.append(str(usb))
    rest.get_by_role("button", name="Choose the Backup…").click()
    expect(rest.get_by_text("Found a backup of 25 photos")).to_be_visible()
    expect(rest.locator(".path-box")).to_have_text(str(data / "Family Archive (restored)"))
    shot("15-restore")
    rest.get_by_role("button", name="Restore").click()
    expect(rest).to_be_hidden(timeout=60_000)  # the app reloads into the restored archive
    expect(page.get_by_text("25 photos", exact=True)).to_be_visible(timeout=30_000)
    assert api("/api/state")["archive"]["root"] == str(data / "Family Archive (restored)")
    expect(page.get_by_role("button", name="✓ Backed Up today")).to_be_visible()
    page.wait_for_timeout(800)
    shot("16-restored")

    # --- A single quick import shows up without needing another one --------------
    single = data.parent / "one more.jpg"
    Image.new("RGB", (300, 200), (120, 110, 100)).save(single, quality=90)
    answers.append(str(single))
    page.get_by_role("button", name="Add Photos…").click()
    expect(page.get_by_text("26 photos", exact=True)).to_be_visible(timeout=15_000)
    expect(page.locator('.tile[title="one more.jpg"]')).to_be_visible()

    # --- Delete: Recently Deleted, put back, delete forever ----------------------
    page.get_by_role("button", name="Select Photos").click()
    page.locator(".tile").nth(0).click()
    page.locator(".tile").nth(1).click()
    page.get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_text("Moved 2 photos to Recently Deleted.")).to_be_visible()
    expect(page.get_by_text("24 photos", exact=True)).to_be_hidden()  # still in select mode
    page.get_by_role("button", name="Done Selecting").click()
    expect(page.get_by_text("24 photos", exact=True)).to_be_visible()
    shot("17-deleted")
    page.get_by_role("button", name="Put Back").click()
    expect(page.get_by_text("26 photos", exact=True)).to_be_visible()

    one_more = next(p for p in api("/api/photos")["photos"] if p["filename"] == "one more.jpg")
    original = data / "Family Archive (restored)" / "originals"
    assert any(original.rglob(f"*{one_more['v'][:12]}*.jpg"))
    page.locator('.tile[title="one more.jpg"]').click()
    page.get_by_role("button", name="🗑 Delete").click()
    expect(page.get_by_text("Moved 1 photo to Recently Deleted.")).to_be_visible()
    expect(page.locator(".viewer")).to_be_visible()  # moved on to a neighbouring photo
    page.keyboard.press("Escape")
    expect(page.get_by_text("25 photos", exact=True)).to_be_visible()
    page.get_by_role("button", name="Recently Deleted (1)").click()
    expect(page.get_by_role("heading", name="Recently Deleted")).to_be_visible()
    page.locator('.tile[title="one more.jpg"]').click()
    shot("18-recently-deleted")
    page.get_by_role("button", name="Delete Forever…").click()  # confirm() auto-accepted
    expect(page.get_by_text("Deleted 1 photo forever.")).to_be_visible()
    expect(page.get_by_text("Nothing here")).to_be_visible()
    assert not any(original.rglob(f"*{one_more['v'][:12]}*"))
    page.get_by_role("button", name="← Back to All Photos").click()
    expect(page.get_by_text("25 photos", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Recently Deleted (1)")).to_be_hidden()

    # --- AI photo tools: nothing downloads without consent; your own model works ---
    ai_dir = data.parent / "ai"
    mine = data.parent / "my model"
    mine.mkdir()
    model_files = {}
    for label, name in [("Model file", "edit.gguf"), ("VAE file", "vae.safetensors"), ("Text encoder", "text.gguf")]:
        (mine / name).write_bytes(b"x")
        model_files[label] = str(mine / name)
    first = api("/api/photos")["photos"][0]["id"]
    page.locator(".tile").first.click()
    page.get_by_role("button", name="✨ Restore").click()
    tools = page.get_by_role("dialog", name="Restore with AI")
    expect(tools.get_by_text("Photo Restoration")).to_be_visible()
    tools.get_by_role("button", name="Open Settings…").click()
    settings = page.get_by_role("dialog", name="Settings")
    expect(settings.get_by_text("Test Card (12 GB)")).to_be_visible()
    expect(settings.get_by_text("Recommended for this computer")).to_be_visible()
    settings.get_by_role("button", name="Download…").click()
    confirm = page.get_by_role("alertdialog", name="Download from the Internet?")
    expect(confirm.get_by_text("huggingface.co", exact=False)).to_be_visible()
    expect(confirm.get_by_role("button", name=re.compile(r"Download \d+ GB"))).to_be_visible()
    shot("19-download-confirm")
    confirm.get_by_role("button", name="Cancel").click()
    expect(confirm).to_be_hidden()
    assert not (ai_dir / "models").exists() and not (ai_dir / "downloads").exists()  # nothing fetched
    settings.get_by_text("Advanced: use your own AI model").click()
    settings.get_by_role("button", name="Add Your Own Model…").click()
    settings.get_by_label("Name", exact=True).fill("Test Model")
    for label, path in model_files.items():
        settings.get_by_label(label, exact=True).fill(path)
    settings.get_by_role("button", name="Save Model").click()
    expect(settings.get_by_role("radio", name="Test Model")).to_be_checked()
    expect(settings.get_by_role("radio", name="Keep the real faces (recommended)")).to_be_checked()
    shot("20-settings")
    settings.get_by_role("button", name="Done").click()
    expect(settings).to_be_hidden()

    page.get_by_role("button", name="✨ Restore").click()
    tools = page.get_by_role("dialog", name="Restore with AI")
    tools.get_by_role("radio", name="Clean Up Dust & Scratches").click()
    shot("21-ai-tools")
    tools.get_by_role("button", name="Clean Up Dust & Scratches").click()
    expect(page.locator(".version-message")).to_contain_text("Here's the AI version", timeout=60_000)
    assert_compare_fits(page)
    page.get_by_role("button", name="Stop Comparing").click()
    page.get_by_role("button", name="🎨 Add Color").click()
    color = page.get_by_role("dialog", name="Add Color with AI")
    expect(color.get_by_role("radio", name=re.compile("^Best"))).to_have_attribute("aria-checked", "true")
    expect(color.get_by_role("radio", name="Keep the real faces (recommended)")).to_be_checked()
    shot("22-colorize-best")
    color.get_by_role("button", name="Add Color").click()
    expect(page.get_by_role("listitem").filter(has_text="Colorized")).to_have_count(2, timeout=60_000)
    expect(page.locator(".version-message")).to_contain_text("Here's the AI version")
    vs = api(f"/api/photos/{first}/versions")["versions"]
    assert [v["label"] for v in vs][-2:] == ["Cleaned Up", "Colorized"], vs
    assert vs[-1]["params"]["mode"] == "faithful" and vs[-1]["model"] == "Test Model", vs[-1]
    assert vs[-2]["is_ai"] and not vs[-2]["shown"]
    page.wait_for_timeout(400)
    shot("23-ai-colorized")

    # --- Notifications: kept under one button, each naming and opening its photo
    page.keyboard.press("Escape")  # leaves the comparison
    page.keyboard.press("Escape")  # closes the viewer
    expect(page.locator(".viewer")).to_be_hidden()
    page.evaluate("""fetch('/api/photos/1/ai-edit', {method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Photo-Archive': '1'},
        body: JSON.stringify({task: 'enhance'})})""")
    bell = page.get_by_role("button", name=re.compile("^Notifications"))
    toast = page.locator(".toast")
    expect(toast).to_contain_text("Grandpa's first car: Enhance finished", timeout=60_000)
    shot("24-notification-toast")
    toast.get_by_role("button", name="Open and Compare").click()
    expect(page.locator(".version-chip.active")).to_contain_text("Enhanced")
    expect(page.get_by_role("button", name="Stop Comparing")).to_be_visible()
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    expect(page.locator(".viewer")).to_be_hidden()

    expect(bell).to_have_accessible_name(re.compile(r"Notifications: \d+ new"))
    bell.click()
    panel = page.get_by_role("dialog", name="Notifications")
    items = panel.locator(".notif-item")
    cleaned = items.filter(has_text="Clean Up Dust & Scratches finished")
    expect(cleaned).to_have_count(1)
    expect(cleaned).to_contain_text("Grandpa's first car")
    expect(items.filter(has_text="All photos are ready to view")).not_to_have_class(re.compile("new"))
    page.wait_for_timeout(300)
    shot("25-notifications")
    expect(bell).to_have_accessible_name("Notifications")  # opening the list marks everything seen
    cleaned.get_by_role("button", name="Open and Compare").click()
    expect(panel).to_be_hidden()
    expect(page.locator(".version-chip.active")).to_contain_text("Cleaned Up")
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    bell.click()
    panel.get_by_role("button", name="Clear All").click()
    expect(panel.get_by_text("Nothing new")).to_be_visible()
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()

    # Dark mode: chosen in Settings, applied at once, remembered after a restart.
    html = page.locator("html")
    expect(html).to_have_attribute("data-theme", "light")  # headless Edge reports a light Windows theme
    page.get_by_role("button", name="⚙ Settings").click()
    settings = page.get_by_role("dialog", name="Settings")
    expect(settings.get_by_role("radio", name="Match Windows")).to_be_checked()
    settings.get_by_text("Dark", exact=True).click()
    expect(html).to_have_attribute("data-theme", "dark")
    page.wait_for_timeout(300)
    shot("24-settings-dark")
    settings.get_by_role("button", name="Done").click()
    page.reload()
    expect(html).to_have_attribute("data-theme", "dark")
    expect(page.locator(".tile").first).to_be_visible()
    page.wait_for_timeout(500)
    shot("25-library-dark")
    page.locator(".tile").nth(1).click()
    people = page.get_by_role("combobox", name="People in this photo")
    people.press_sequentially("au")  # matches "Aunt Mary" only
    options = page.get_by_role("listbox").get_by_role("option")
    expect(options).to_have_count(1)
    expect(options.first).to_have_accessible_name("Aunt Mary")
    page.wait_for_timeout(300)
    shot("26-viewer-dark-suggestion")
    page.keyboard.press("Escape")  # closes only the list
    expect(options).to_have_count(0)
    expect(page.locator(".viewer")).to_be_visible()
    people.press_sequentially("n")
    options.first.click()
    expect(page.locator(".details .chip", has_text="Aunt Mary")).to_be_visible()
    expect(page.get_by_text("✓ Saved")).to_be_visible()
    page.keyboard.press("Escape")  # leaves the name box
    page.keyboard.press("Escape")  # closes the viewer
    page.get_by_role("button", name="⚙ Settings").click()
    page.get_by_role("dialog", name="Settings").get_by_text("Match Windows", exact=True).click()
    expect(html).to_have_attribute("data-theme", "light")


def remove_tree(path: Path) -> None:
    """Windows releases a killed process's files a moment after it exits."""
    for attempt in range(20):
        try:
            shutil.rmtree(path, onexc=lambda f, p, e: (os.chmod(p, stat.S_IWRITE), f(p)))
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.5)


def main() -> int:
    shots = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / "photo-archive-tour"
    if shots.exists():
        shutil.rmtree(shots)
    shots.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="photo-archive-tour-"))
    data, scans = work / "data", work / "scans"
    data.mkdir()
    make_scans(scans)

    env = dict(
        os.environ,
        PHOTO_ARCHIVE_DATA_DIR=str(work / "appdata"),
        PHOTO_ARCHIVE_DEFAULT_ROOT=str(work / "default-location"),  # never the real default
        PHOTO_ARCHIVE_AI_DIR=str(work / "ai"),
        PHOTO_ARCHIVE_FAKE_GPU="nvidia:Test Card:12",
        PHOTO_ARCHIVE_FAKE_RAM_GB="64",
        PHOTO_ARCHIVE_SD_CLI=json.dumps([sys.executable, str(BACKEND / "tests" / "fake_sd.py")]),
    )
    if not (REAL_MODELS / "ddcolor_modelscope.onnx").is_file():
        from tests.fake_models import fake_colorizer

        (work / "models").mkdir()
        fake_colorizer(work / "models" / "ddcolor_modelscope.onnx")
        env["PHOTO_ARCHIVE_MODELS_DIR"] = str(work / "models")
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
            page.on("pageerror", lambda e: errors.append(str(e)))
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
    print(f"UI tour passed. Screenshots: {shots}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
