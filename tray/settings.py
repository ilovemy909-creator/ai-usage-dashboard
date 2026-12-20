"""Settings shared by the tray icon and the pop-up."""

from __future__ import annotations

import json
import os
from pathlib import Path


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".cache")
    return Path(base) / "ai-usage-tray"


def load_on_top() -> bool:
    try:
        return bool(json.loads((data_dir() / "settings.json").read_text())["on_top"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def save_on_top(value: bool) -> None:
    try:
        data_dir().mkdir(parents=True, exist_ok=True)
        (data_dir() / "settings.json").write_text(json.dumps({"on_top": value}))
    except OSError:
        pass  # Only the remembered choice is lost
