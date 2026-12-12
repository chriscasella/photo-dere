# Project Context: Family Photo Archive & Restoration App

## 1. Project Overview & Goal
A local-first Windows desktop application for archiving, describing, and restoring a large collection of scanned family photographs (built first as a Christmas gift for a parent archiving a 100-year collection, but designed so **anyone** can install and use it).

**Primary Objective:** Ship a polished, rock-solid, easy-to-use v1 by **December 25, 2026**. Prioritize reliability, data safety, and a clean user experience over over-engineered abstractions. Features not ready by Dec 25 ship as later updates.

### Target User Persona
* **User:** Non-technical person managing thousands of scanned family photos on an ordinary Windows 10/11 PC (no assumption of a capable GPU).
* **UX Requirements:**
  * Installed via a normal Windows installer; launched from a Start Menu / desktop shortcut. Zero terminal usage, ever.
  * Clean, uncluttered, high-contrast UI with large, clearly labeled controls and forgiving workflows (undo/revert everywhere).
  * Fast browsing and responsive feedback (progress bars with time estimates for AI tasks).

---

## 2. Core Architectural Principles (Non-Negotiable)
1. **100% Offline:** No cloud services, no telemetry, no network calls at runtime. All AI models ship inside the installer; nothing is downloaded on first run. The app must work on a machine that has never been online.
2. **Non-Destructive Vault:** Original scans are copied into the vault and **never modified, overwritten, or deleted** by the app — not even their metadata. Vault files are marked read-only. All restorations, colorizations, and edits are saved as linked derivative files.
3. **Future-Proof Metadata:** All user-entered metadata (titles, descriptions, fuzzy dates, people, places, tags) lives in SQLite **and** outside the database:
   * Next to each original: an **XMP sidecar** (`<name>.xmp`) — standard format readable by Lightroom, digiKam, etc.
   * Embedded directly (XMP, plus the Windows EXIF Title/Comments/Tags/Date taken fields) in every derivative and every exported file, written natively by lossless JPEG segment splicing (no ExifTool needed).
   * If the app stops working in 20 years, the family history remains attached to the images.
4. **Data Safety First:** Disk failure is the biggest risk to the archive. Built-in backup, integrity verification, and portable relative paths are v1 features, not stretch goals.
5. **Graceful AI Execution:** AI jobs run in a persistent background queue (survives restarts), one at a time, with progress and cancel. The UI never freezes. Every AI feature must run acceptably on **CPU only**; GPU acceleration is a bonus when available.
6. **Honest AI Output:** AI restoration and colorization invent detail. AI derivatives are always labeled as such in the UI, tagged as AI-generated in their XMP, and never silently substituted for the original in exports.

---

## 3. Tech Stack (Decided)

### Application
* **Backend:** Python 3.12 + `FastAPI` + `uvicorn`, serving the API and the built frontend on `127.0.0.1` (random free port).
* **Frontend:** `React` + `TypeScript` + `Vite`, built to static files served by FastAPI.
* **Desktop shell:** `pywebview` (Edge WebView2 backend) — the app opens in its own native window, not a browser tab. Installer bundles the WebView2 bootstrapper for Win10 machines lacking it.
* **Packaging:** `PyInstaller` (one-folder build) wrapped in an **Inno Setup** installer (Start Menu + desktop shortcut, uninstaller that never touches the archive folder).
* **Single-instance:** second launch focuses the existing window instead of starting a second server.

### Database & Metadata
* `SQLite` (WAL mode, single file inside the archive folder). Plain SQL via `sqlite3` + small repository layer; no heavy ORM. Schema migrations via a simple versioned `migrations/` folder.
* **XMP sidecars** are generated directly by the app (`app/xmp.py`, standard Dublin Core / Photoshop / IPTC fields plus an `fpa:` namespace for fuzzy dates and provenance) — no external tool needed.
* **Metadata embedding:** native (no ExifTool): XMP and EXIF blocks are spliced into JPEGs without re-encoding; non-JPEG sources are exported as JPEG q95 with both blocks.

### AI & Image Processing (all offline, CPU-capable)
**Runtime:** `onnxruntime-directml` — runs on CPU everywhere and auto-uses any DirectX 12 GPU (NVIDIA, AMD, or Intel integrated) when present. **No PyTorch/CUDA in the shipped app** (keeps the installer ~1–1.5 GB instead of 5+ GB and avoids driver issues). Models are converted to ONNX at build time.

| Task | Model | Notes |
|---|---|---|
| Face restoration | `CodeFormer` (ONNX) | Expose fidelity slider (`w`); default toward fidelity. Faces only, pasted back into the image. |
| Upscaling / detail | `Real-ESRGAN` x2/x4 (ONNX) | Tiled processing; slow on CPU for big scans — run on preview-size or user-selected region by default. |
| Colorization | `DDColor` (ONNX) | Infer at low res, transfer chroma onto full-res luminance (fast, keeps full detail). |
| Scratch/dust cleanup | `LaMa` (ONNX) | Crop to mask bounding box + padding, inpaint, paste back. Frontend canvas brush for masks. |
| Face detection & embeddings | `InsightFace` buffalo (ONNX) | Cosine-similarity clustering; embeddings stored in SQLite. |
| Voice-to-text | `faster-whisper` (CTranslate2, int8, `small` or `base`) | CPU-friendly. |
| Basic editing | `Pillow` + `OpenCV` | Crop, rotate, deskew, brightness/contrast/exposure. |
| Duplicate detection | SHA-256 (exact) + `imagehash` pHash (near) | |

> **Licensing note:** CodeFormer (S-Lab, non-commercial) and InsightFace pretrained models (non-commercial research) are fine for free personal use. If the app is ever distributed commercially, these must be swapped (e.g., GFPGAN — Apache 2.0; a commercially licensed face model). Real-ESRGAN (BSD), DDColor (Apache 2.0), LaMa (Apache 2.0), faster-whisper (MIT) are permissive.

---

## 4. Prioritized Feature Roadmap

### v1 — Christmas Release (Dec 25)
* **Archive setup:** First-run wizard: choose where the archive lives (default `Documents\Family Archive`), and optionally a backup location.
* **Import:** Import folders/files (JPEG, TIFF incl. 16-bit, PNG). Copy into vault, SHA-256 hash, skip exact duplicates, record original filename and source folder path. Generate thumbnail (~400px) and preview (~2048px) tiers. Progress bar; import continues in background.
* **Grid browsing:** Fast virtualized grid of thousands of photos; sort by date / import order; filter by decade, person, place, tag, "needs info" (no date / no description).
* **Photo viewer:** Large preview, zoom to full-res, version switcher (original + derivatives), before/after slider.
* **Descriptions:** Title, story/description, location, tags, people (manual tagging, no face detection yet).
* **Fuzzy dates:** Accept natural input ("circa 1938", "summer 1965", "1940s", "June 3 1952", "1950–1955"); store display string + sortable start/end range + precision + source ("stamped on back", "per Aunt Mary").
* **Bulk edit:** Multi-select photos and set date/place/people/tags in one action.
* **Basic editor:** Crop, rotate (90° + fine straighten), auto-deskew, brightness/contrast/exposure. Output is a derivative.
* **One AI feature:** One-click **Restore** (CodeFormer faces + light upscale) **or** **Colorize** (DDColor) — whichever is most solid on CPU by Day 10. Background queue with progress/cancel.
* **Undo/revert:** Revert to any prior version; metadata edit history with undo.
* **Metadata sync:** XMP sidecars for originals; embedded metadata for derivatives.
* **Backup:** One-click backup to an external drive/folder (incremental copy + safe SQLite `.backup`), "last backed up N days ago" reminder, restore-from-backup.
* **Integrity check:** Re-hash vault and report any changed/missing originals.
* **Simple export:** Selected photos → folder of full-res JPEGs with metadata embedded, human-readable filenames (`1952-06 Lake house - Grandma and Joe.jpg`).

### v1.1 — January
* The other of Restore / Colorize.
* **Interactive scratch/dust cleanup** (LaMa + brush mask).
* **Voice memos + auto-transcription** (record in-app, save `.wav`/`.opus`, transcribe with faster-whisper, insert into description for review).
* **Front-and-back linking** (attach back-of-photo scan; display flip view). OCR deferred.
* **Triage mode:** full-screen keyboard-driven pass through photos needing info.
* **"Who is this?" flags** + export a printable question list for relatives.
* **Watch folder:** auto-import from the scanner's output folder.

### v1.2+ — Later
* **Face detection & clustering** with bulk labeling ("label Uncle Joe once").
* **Near-duplicate detection** (pHash) with review UI.
* **Multi-photo auto-crop & deskew** from flatbed scans.
* **Static family album export:** self-contained offline HTML site (stories, audio, restored + original images) for USB drives.
* **Handwriting OCR** for back-of-photo notes (offline model, e.g., TrOCR) — quality-gated.

---

## 5. Data Model & Storage Layout

### File System Layout (all paths in DB are relative to the archive root)
```text
<Archive Root>/                    # e.g. Documents\Family Archive — portable as a whole
├── archive.db                     # SQLite database (WAL)
├── originals/                     # READ-ONLY vault: <sha256[:2]>/<sha256>.<ext> + .xmp sidecar (content-addressed: re-running an interrupted import is safe)
├── derivatives/                   # Restored/colorized/edited versions (metadata embedded)
├── cache/
│   ├── thumbs/                    # ~400px WebP (regenerable)
│   └── previews/                  # ~2048px WebP/JPEG (regenerable)
├── audio/                         # Voice memos linked to photo IDs
├── exports/                       # Generated exports
└── logs/                          # Rotating app logs (for support/debugging)
```
App install dir (Program Files) holds code, models, and ExifTool — never user data.

### Core Database Entities
* **Photo:** `id`, `uuid`, `original_path`, `original_filename`, `source_folder`, `sha256`, `phash`, `width`, `height`, `back_photo_id` (nullable, self-ref), `primary_derivative_id` (nullable), `title`, `description`, `location`, `fuzzy_date_display`, `sort_date_start`, `sort_date_end`, `date_precision` (`day|month|season|year|decade|range|unknown`), `date_source`, `needs_info` (bool), `collection_id`, `imported_at`, `updated_at`.
* **Derivative:** `id`, `photo_id`, `parent_derivative_id` (nullable — chains, e.g. colorize the restored version), `file_path`, `operation_type` (`edit|restore|colorize|cleanup|upscale`), `parameters_json`, `is_ai_generated`, `model_name`, `model_version`, `created_at`.
* **Collection:** `id`, `name`, `description` — physical provenance ("Shoebox 3", "Grandma's red album").
* **Person:** `id`, `name`, `birth_year`, `death_year`, `relationship_note`, `cover_face_id`.
* **PhotoPerson:** `photo_id`, `person_id`, `source` (`manual|face`) — people in a photo even without a detectable face.
* **FaceTag:** `id`, `photo_id`, `person_id` (nullable until labeled), `bbox_json`, `embedding_blob`, `confirmed` (bool).
* **Tag / PhotoTag:** free-form keywords.
* **VoiceMemo:** `id`, `photo_id`, `audio_path`, `transcript`, `duration_seconds`, `created_at`.
* **Job:** `id`, `type`, `photo_id`, `params_json`, `status` (`queued|running|done|failed|cancelled`), `progress`, `error`, `created_at`, `finished_at` — persistent queue.
* **MetadataHistory:** `id`, `photo_id`, `field`, `old_value`, `new_value`, `changed_at` — powers metadata undo.
* **Settings:** key/value (backup location, last backup time, UI prefs).

---

## 6. Agent Guidelines
* **The agent does the implementation.** Hardware, AI mode, and stack decisions are made (see §2–3); don't re-ask them.
* **Design for any Windows 10/11 PC:** assume CPU-only and 8 GB RAM as the baseline. Stream/tiling for large TIFFs; never load a full archive of images into memory.
* **No network code paths** in the shipped app (no update checks, no model downloads, no CDN assets — bundle fonts/icons).
* **Keep State Simple:** straightforward REST endpoints, plain SQL, predictable relative file paths. No microservices.
* **Working vertical slices:** every day should end with a runnable app. Packaging is tested early (by Day 6) on a clean Windows VM, not left to the end.
* **Test what protects data:** automated tests for vault immutability, import/dedupe, fuzzy date parsing, XMP round-trip, backup/restore, and migrations.

## 7. Schedule to Dec 25
| Dates | Deliverable |
|---|---|
| Dec 11–13 | Repo scaffold, archive setup, vault import + hashing/dedupe, thumbs/previews, grid view, pywebview shell |
| Dec 14–16 | Viewer, metadata fields, fuzzy dates, bulk edit, search/filter, XMP sidecars, first PyInstaller build on clean VM |
| Dec 17–18 | Basic editor (crop/rotate/deskew/tone), derivatives, before/after slider, revert, metadata undo |
| Dec 19–20 | Job queue + one AI feature (ONNX/DirectML), CPU performance tuning |
| Dec 21–22 | Backup/restore, integrity check, simple export, Inno Setup installer |
| Dec 23–24 | Clean-machine QA (Win10 + Win11, CPU-only), bug fixes, polish, gift-ready build |
