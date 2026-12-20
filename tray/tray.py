"""Optional tray icon for the AI Usage Dashboard (Windows; macOS experimental).

Shows the highest weekly usage as a coloured bar. "Show usage" opens the compact
view in a small window and "Open dashboard" opens the full page. The dashboard
server must already be running. Needs the packages in requirements.txt.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import urllib.request
import webbrowser

DEFAULT_URL = "http://localhost:8080"
REFRESH_SECONDS = 60
STALE_SECONDS = 15 * 60
POPUP_WIDTH, POPUP_HEIGHT = 420, 200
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
    draw.rounded_rectangle((12, 2, 52, 62), radius=8, fill="#192233", outline="#8ea0ba", width=3)
    height = round(52 * min(100.0, max(0.0, percent)) / 100)
    if height:
        draw.rectangle((17, 57 - height, 47, 57), fill=COLOURS[colour])
    return image


def find_browser() -> str | None:
    """A Chromium browser, which can show a page as a bare app window."""
    if sys.platform == "win32":
        for root in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            for tail in (r"Microsoft\Edge\Application\msedge.exe",
                         r"Google\Chrome\Application\chrome.exe"):
                path = Path(os.environ.get(root, "")) / tail
                if os.environ.get(root) and path.is_file():
                    return str(path)
    if sys.platform == "darwin":
        for path in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                     "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"):
            if Path(path).is_file():
                return path
    return shutil.which("chromium") or shutil.which("google-chrome")


def popup_position() -> str | None:
    """Bottom-right corner of the Windows work area, next to the tray."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    area = wintypes.RECT()
    if not ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0):
        return None
    return f"{area.right - POPUP_WIDTH - 12},{area.bottom - POPUP_HEIGHT - 12}"


class Popup:
    """The compact view window. Choosing "Show usage" again closes it."""

    def __init__(self, url: str) -> None:
        self.url = f"{url}/?view=compact"
        self.process: subprocess.Popen | None = None

    def close(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
        self.process = None

    def toggle(self) -> None:
        if self.process and self.process.poll() is None:
            self.close()
            return
        browser = find_browser()
        if not browser:
            webbrowser.open(self.url)
            return
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".cache")
        args = [
            browser,
            f"--app={self.url}",
            # A separate profile so the window size and position are respected
            f"--user-data-dir={Path(base) / 'ai-usage-tray' / 'browser'}",
            f"--window-size={POPUP_WIDTH},{POPUP_HEIGHT}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        position = popup_position()
        if position:
            args.append(f"--window-position={position}")
        self.process = subprocess.Popen(args)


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
            pystray.MenuItem("Open dashboard", lambda: webbrowser.open(url)),
            pystray.MenuItem("Quit", quit_tray),
        ),
    )
    icon.run(setup=refresh)


if __name__ == "__main__":
    main()
