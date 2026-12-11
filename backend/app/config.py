"""Small per-user config file (which archive to open, UI preferences)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from .paths import user_data_dir

log = logging.getLogger(__name__)


def config_path() -> Path:
    return user_data_dir() / "config.json"


def load() -> dict[str, Any]:
    path = config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("Config file unreadable; starting fresh (old copy kept)")
        try:
            os.replace(path, path.with_suffix(".json.corrupt"))
        except OSError:
            pass
        return {}


def save(cfg: dict[str, Any]) -> None:
    path = config_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def update(**changes: Any) -> dict[str, Any]:
    cfg = load()
    cfg.update(changes)
    save(cfg)
    return cfg
