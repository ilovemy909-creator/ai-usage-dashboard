"""The compact view in a frameless window. Started and stopped by tray.py."""

from __future__ import annotations

import argparse
import sys
import webbrowser

import webview

from settings import load_on_top, save_on_top

WIDTH, HEIGHT = 420, 168
MARGIN = 12

# Left click hides (a drag still moves the window); right click opens a menu
CONTROLS_JS = """
(() => {
  let onTop = ON_TOP, start = null;
  const menu = document.createElement('div');
  menu.id = 'panel-menu';
  menu.style.cssText = 'position:fixed;display:none;z-index:99;min-width:160px;padding:4px;'
    + 'background:#192233;border:1px solid #3a4a68;border-radius:8px;font-size:13px';
  const add = (label, action) => {
    const item = document.createElement('div');
    item.textContent = label;
    item.style.cssText = 'padding:6px 10px;border-radius:5px;cursor:pointer;white-space:nowrap';
    item.onmouseenter = () => item.style.background = '#2a3750';
    item.onmouseleave = () => item.style.background = '';
    item.onclick = () => { menu.style.display = 'none'; action(item); };
    menu.appendChild(item);
  };
  const topLabel = () => (onTop ? '\\u2713 ' : '\\u2003') + 'Keep on top';
  add('\\u2003Open dashboard', () => pywebview.api.open_dashboard());
  add(topLabel(), item => pywebview.api.toggle_on_top().then(v => { onTop = v; item.textContent = topLabel(); }));
  add('\\u2003Hide', () => pywebview.api.hide());
  document.body.appendChild(menu);

  addEventListener('contextmenu', e => {
    e.preventDefault();
    menu.style.display = 'block';
    menu.style.left = Math.max(4, Math.min(e.clientX, innerWidth - menu.offsetWidth - 4)) + 'px';
    menu.style.top = Math.max(4, Math.min(e.clientY, innerHeight - menu.offsetHeight - 4)) + 'px';
  });
  addEventListener('mousedown', e => {
    start = e.button === 0 && !menu.contains(e.target) ? [e.screenX, e.screenY] : null;
  }, true);
  addEventListener('mouseup', e => {
    if (!start || e.button !== 0) return;
    const moved = Math.hypot(e.screenX - start[0], e.screenY - start[1]);
    start = null;
    if (moved > 4) return;
    if (menu.style.display === 'block') menu.style.display = 'none';
    else pywebview.api.hide();
  }, true);
  addEventListener('keydown', e => { if (e.key === 'Escape') pywebview.api.hide(); });
})();
"""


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

    def hide() -> None:
        window.destroy()

    def open_dashboard() -> None:
        webbrowser.open(args.url.split("?")[0])

    def toggle_on_top() -> bool:
        value = not load_on_top()
        save_on_top(value)
        window.on_top = value
        return value

    def add_controls() -> None:
        window.expose(hide, open_dashboard, toggle_on_top)
        window.evaluate_js(CONTROLS_JS.replace("ON_TOP", "true" if load_on_top() else "false"))

    window.events.shown += place
    window.events.loaded += add_controls
    webview.start()


if __name__ == "__main__":
    main()
