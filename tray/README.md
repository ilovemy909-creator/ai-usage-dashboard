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
- Use `--url` if the dashboard is not on `http://localhost:8080`.
