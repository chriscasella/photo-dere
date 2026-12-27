"""Desktop entry point: starts the local server and opens the app window.

Run with `python desktop.py` (development) or as the packaged executable."""

from __future__ import annotations

import json
import logging
import logging.handlers
import socket
import sys
import threading
import time
import urllib.request

import uvicorn
import webview

from app import __version__
from app.paths import APP_NAME, user_data_dir

log = logging.getLogger("desktop")

_MUTEX_NAME = "Local\\FamilyPhotoArchive-SingleInstance"
_PHOTO_TYPES = (
    "Photos (*.jpg;*.jpeg;*.tif;*.tiff;*.png;*.bmp;*.webp)",
    "All files (*.*)",
)


def setup_logging() -> None:
    log_dir = user_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        log_dir / "app.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr:  # absent in a windowed (no console) build
        root.addHandler(logging.StreamHandler())


def show_error(message: str) -> None:
    log.error(message)
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
    else:
        print(message, file=sys.stderr)


def acquire_single_instance():
    """Returns a mutex handle if we're the first instance, else None."""
    if sys.platform != "win32":
        return object()
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def focus_existing_instance() -> None:
    try:
        port = json.loads((user_data_dir() / "instance.json").read_text())["port"]
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/focus", method="POST", headers={"X-Photo-Archive": "1"}
        )
        urllib.request.urlopen(req, timeout=3).close()
    except Exception:
        log.exception("Could not reach the running instance")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class NativeApi:
    """Exposed to the page as window.pywebview.api."""

    def pick_folder(self):
        result = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
        return result[0] if result else None

    def pick_files(self):
        result = webview.windows[0].create_file_dialog(
            webview.OPEN_DIALOG, allow_multiple=True, file_types=_PHOTO_TYPES
        )
        return list(result) if result else None

    def pick_model_file(self):
        result = webview.windows[0].create_file_dialog(
            webview.OPEN_DIALOG, file_types=("AI model files (*.gguf;*.safetensors;*.ckpt;*.pt)", "All files (*.*)")
        )
        return result[0] if result else None

    def family_sign_in(self, address):
        return family_sign_in(str(address))


def family_sign_in(address: str, timeout: float = 900) -> dict:
    """Open the family website in a window of its own, let the person sign in
    with the code from their email, and keep that sign-in for the app."""
    from urllib.parse import urlsplit

    from app.share import joined

    window = None
    try:
        host = joined.clean_host(address)
        window = webview.create_window("Sign in to the family website", f"https://{host}/", width=560, height=720)
        deadline = time.monotonic() + timeout
        tried: set[str] = set()
        while time.monotonic() < deadline:
            time.sleep(0.7)
            if window.events.closed.is_set():
                return {"ok": False, "error": None}  # changed their mind
            if not window.events.loaded.is_set():
                continue
            # Cloudflare's own sign-in page keeps a cookie with the same name: only the website's counts.
            if (urlsplit(window.get_current_url() or "").hostname or "").lower() != host:
                continue
            for jar in window.get_cookies() or []:
                morsel = jar.get("CF_Authorization")
                if morsel is None or morsel.value in tried or morsel["domain"].lstrip(".").lower() != host:
                    continue
                tried.add(morsel.value)
                site = joined.sign_in(host, morsel.value)
                return {"ok": True, "site": site}
        return {"ok": False, "error": "Signing in took too long. Please try again."}
    except joined.FamilySiteError as e:
        return {"ok": False, "error": str(e)}
    except Exception:  # noqa: BLE001
        log.exception("Couldn't sign in to the family website")
        return {"ok": False, "error": "The sign-in window didn't work. Please try again."}
    finally:
        if window is not None and not window.events.closed.is_set():
            window.destroy()


def main() -> int:
    setup_logging()
    log.info("Starting %s %s", APP_NAME, __version__)

    mutex = acquire_single_instance()
    if mutex is None:
        focus_existing_instance()
        return 0

    from app.main import app
    from app.state import state

    state.native = True
    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    thread = threading.Thread(target=server.run, name="server", daemon=True)
    thread.start()

    deadline = time.monotonic() + 30
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            show_error("Family Photo Archive couldn't start. Please restart your computer and try again.")
            return 1
        time.sleep(0.05)

    (user_data_dir() / "instance.json").write_text(json.dumps({"port": port}))

    window = webview.create_window(
        APP_NAME,
        f"http://127.0.0.1:{port}/",
        js_api=NativeApi(),
        width=1280,
        height=860,
        min_size=(900, 600),
        background_color="#ECEEEA",
        text_select=True,
    )

    def focus():
        window.restore()
        window.show()
        window.on_top = True
        window.on_top = False

    state.focus_window = focus

    webview.start(
        private_mode=False,
        storage_path=str(user_data_dir() / "webview"),
        debug="--debug" in sys.argv,
    )

    log.info("Window closed; shutting down")
    server.should_exit = True
    thread.join(timeout=15)
    return 0


if __name__ == "__main__":
    sys.exit(main())
