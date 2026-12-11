"""Process-wide state: the open archive and the job runner."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from . import config
from .archive import Archive, ArchiveError, open_existing
from .jobs import JobRunner

log = logging.getLogger(__name__)


class AppState:
    def __init__(self) -> None:
        self.archive: Archive | None = None
        self.archive_error: str | None = None
        self.runner = JobRunner(lambda: self.archive)
        self.focus_window: Callable[[], None] | None = None  # set by the desktop shell
        self.native = False  # True when running inside the desktop window

    def load_from_config(self) -> None:
        self.archive = None
        self.archive_error = None
        root = config.load().get("archive_root")
        if not root:
            return
        try:
            self.archive = open_existing(Path(root))
        except ArchiveError as e:
            self.archive_error = str(e)
        except Exception as e:
            log.exception("Failed to open archive at %s", root)
            self.archive_error = f"Couldn't open your photo archive at {root}: {e}"

    def set_archive(self, archive: Archive) -> None:
        self.archive = archive
        self.archive_error = None
        config.update(archive_root=str(archive.root))
        self.runner.wake()


state = AppState()
