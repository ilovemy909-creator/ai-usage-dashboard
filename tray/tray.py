"""Optional tray icon for the AI Usage Dashboard (Windows; macOS experimental).

Shows the highest weekly usage as a coloured ring. "Show usage" opens the compact
view in a small window and "Open dashboard" opens the full page. The dashboard
server must already be running. Needs the packages in requirements.txt.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import urllib.request
import webbrowser

DEFAULT_URL = "http://localhost:8080"
REFRESH_SECONDS = 60
STALE_SECONDS = 15 * 60
COLOURS = {"green": "#22c55e", "amber": "#f59e0b", "red": "#ef4444", "grey": "#8ea0ba"}


def parse_time(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def colour_for(limit: dict, now: datetime) -> str:
    """Same pace-aware rules as barColorClass in index.html."""
    used = float(limit.get("percent_used") or 0)
    if used > 85:
        return "red"
    resets, window = parse_time(limit.get("resets_at")), limit.get("window_seconds")
    if resets and window:
        left = max(0.0, (resets - now).total_seconds())
        expected = max(0.0, window - left) / window * 100
        if used - expected >= 15:
            return "red"
        if used - expected >= 5:
            return "amber"
    return "amber" if used >= 60 else "green"


def summarise(data: dict, now: datetime) -> tuple[float, str, str]:
    """Return (highest weekly %, its colour, hover text)."""
    weekly = [
        (provider.get("name", "?"), limit)
        for provider in data.get("providers", [])
        if provider.get("status") == "ok"
        for limit in provider.get("limits", [])
        if limit.get("window") == "weekly"
    ]
    if not weekly:
        return 0.0, "grey", "AI usage: no weekly limits"
    top = max((limit for _, limit in weekly), key=lambda l: l.get("percent_used") or 0)
    percent = float(top.get("percent_used") or 0)
    updated = parse_time(data.get("updated"))
    stale = not updated or (now - updated).total_seconds() > STALE_SECONDS
    lines = [
        f"{name if limit.get('label') in (None, '', 'All models') else limit['label']}: "
        f"{round(limit.get('percent_used') or 0)}%"
        for name, limit in weekly
    ]
    # Windows cuts tray hover text off at 127 characters
    text = "\n".join((["Out of date"] if stale else []) + lines)[:127]
    return percent, "grey" if stale else colour_for(top, now), text


def read_usage(url: str) -> tuple[float, str, str]:
    try:
        with urllib.request.urlopen(f"{url}/data/usage.json", timeout=10) as response:
            return summarise(json.load(response), datetime.now(timezone.utc))
    except (OSError, ValueError):
        return 0.0, "grey", "AI usage: dashboard not reachable"


def draw_icon(percent: float, colour: str):
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((2, 2, 62, 62), fill="#192233")
    draw.arc((3, 3, 61, 61), 0, 360, fill="#4a5a78", width=14)
    sweep = 360 * min(100.0, max(0.0, percent)) / 100
    if sweep:
        draw.arc((3, 3, 61, 61), -90, sweep - 90, fill=COLOURS[colour], width=14)
    return image


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".cache")
    return Path(base) / "ai-usage-tray"


class Popup:
    """The compact view window, run as popup.py so each GUI has its own process."""

    def __init__(self, url: str) -> None:
        self.url = f"{url}/?view=compact"
        self.process: subprocess.Popen | None = None
        self.settings = data_dir() / "settings.json"
        try:
            self.on_top = bool(json.loads(self.settings.read_text())["on_top"])
        except (OSError, ValueError, KeyError, TypeError):
            self.on_top = False

    def is_open(self) -> bool:
        return bool(self.process and self.process.poll() is None)

    def open(self) -> None:
        args = [sys.executable, str(Path(__file__).with_name("popup.py")), self.url]
        if self.on_top:
            args.append("--on-top")
        self.process = subprocess.Popen(args)

    def close(self) -> None:
        if self.is_open():
            self.process.terminate()
            self.process.wait(timeout=10)
        self.process = None

    def toggle(self) -> None:
        if self.is_open():
            self.close()
        else:
            self.open()

    def toggle_on_top(self) -> None:
        self.on_top = not self.on_top
        try:
            self.settings.parent.mkdir(parents=True, exist_ok=True)
            self.settings.write_text(json.dumps({"on_top": self.on_top}))
        except OSError:
            pass  # Still applies until the tray is closed
        if self.is_open():
            self.close()
            self.open()


def main() -> None:
    parser = argparse.ArgumentParser(description="Tray icon for the AI Usage Dashboard.")
    parser.add_argument("--url", default=DEFAULT_URL, help=f"Dashboard address (default: {DEFAULT_URL}).")
    url = parser.parse_args().url.rstrip("/")

    import pystray

    popup = Popup(url)
    stop = threading.Event()

    def refresh(icon) -> None:
        icon.visible = True
        while not stop.is_set():
            percent, colour, text = read_usage(url)
            icon.icon = draw_icon(percent, colour)
            icon.title = text
            stop.wait(REFRESH_SECONDS)

    def quit_tray(icon) -> None:
        stop.set()
        popup.close()
        icon.stop()

    icon = pystray.Icon(
        "ai-usage",
        draw_icon(0, "grey"),
        "AI usage",
        pystray.Menu(
            pystray.MenuItem("Show usage", lambda: popup.toggle(), default=True),
            pystray.MenuItem(
                "Keep on top",
                lambda: popup.toggle_on_top(),
                checked=lambda item: popup.on_top,
            ),
            pystray.MenuItem("Open dashboard", lambda: webbrowser.open(url)),
            pystray.MenuItem("Quit", quit_tray),
        ),
    )
    icon.run(setup=refresh)


if __name__ == "__main__":
    main()
