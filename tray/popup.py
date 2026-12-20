"""The compact view in a frameless window. Started and stopped by tray.py."""

from __future__ import annotations

import argparse
import sys

import webview

WIDTH, HEIGHT = 420, 168
MARGIN = 12


def place_window(handle: int) -> None:
    """Size the window, put it by the tray and keep it off the taskbar.

    Done with the Windows API after the window exists: changing ShowInTaskbar
    recreates the window and aborts the web view, and frameless windows do not
    come out at the requested size.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hwnd = wintypes.HWND(handle)
    area = wintypes.RECT()
    if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0):
        return
    scale = user32.GetDpiForWindow(hwnd) / 96
    width, height, margin = (round(v * scale) for v in (WIDTH, HEIGHT, MARGIN))
    style = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, (style | 0x80) & ~0x40000)  # tool window
    user32.SetWindowPos(
        hwnd, None, area.right - width - margin, area.bottom - height - margin,
        width, height, 0x0004 | 0x0010 | 0x0020,  # keep order, no focus change
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Compact usage pop-up.")
    parser.add_argument("url")
    parser.add_argument("--on-top", action="store_true")
    args = parser.parse_args()

    window = webview.create_window(
        "AI usage",
        args.url,
        width=WIDTH,
        height=HEIGHT,
        frameless=True,
        easy_drag=True,
        on_top=args.on_top,
        background_color="#0b0f17",
    )

    def place() -> None:
        if sys.platform == "win32":
            place_window(window.native.Handle.ToInt64())

    def close_on_escape() -> None:
        window.expose(window.destroy)
        window.evaluate_js(
            "addEventListener('keydown', e => { if (e.key === 'Escape') pywebview.api.destroy(); })"
        )

    window.events.shown += place
    window.events.loaded += close_on_escape
    webview.start()


if __name__ == "__main__":
    main()
