# Tray icon (optional)

A tray icon for Windows (macOS is experimental and untested). The dashboard
itself needs none of this. Start `server.py` first.

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pythonw tray.py
```

On macOS use `python3`, `.venv/bin/pip` and `.venv/bin/python`.

- Click the icon (Windows) or choose **Show usage** for the compact view.
- **Open dashboard** opens the full page in your browser.
- The compact view has no window frame: drag it to move it, left click or Esc to hide it, right click for a menu.
- Tick **Keep on top** to keep it above other windows.
- Use `--url` if the dashboard is not on `http://localhost:8080`.

## Start with Windows

Press `Win + R`, run `shell:startup`, and add a shortcut there to
`.venv\Scripts\pythonw.exe` with `tray.py` as its argument and this folder as
**Start in**. If the dashboard runs in WSL, copy this `tray` folder to a normal
Windows folder first.
