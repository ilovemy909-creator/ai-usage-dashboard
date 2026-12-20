# AI Usage Dashboard

A lightweight, zero-dependency local web dashboard that tracks your subscription quota usage and pacing across **Claude Code**, **Google Antigravity**, **OpenAI Codex**, and any custom CLI provider.

![AI Usage Dashboard](docs/screenshot.png)

## Features

- **Zero dependencies:** Python 3.11+ standard library only (`collector.py`, `server.py`) and a single static `index.html` (no frameworks, no CDN).
- **Local & private:** Binds to `127.0.0.1:8080` by default. Never stores, reads, or prints API keys or credential files — reuses the CLIs you are already signed into.
- **Zero quota consumption:** Queries lightweight account-status metadata only (0 LLM tokens used).
- **Time-window layout:**
  - **5-Hour Usage** (top): vertical bar chart columns with dashed 60%/85% guides and horizontal pace markers.
  - **Weekly Usage** (middle): horizontal progress bars across all detected models with pace-aware green/amber/red colours and linear expected-pace markers.
  - **Weekly Activity & Combined Utilisation** (bottom): blue heatmap-matched combined weekly bar and a 52-week blue heatmap (`Combined` + each model) with hover tooltips.
- **Auto-detect & extensible:** Automatically detects whichever supported CLIs are installed and skips missing ones cleanly. Add any other AI tool via `config.json`.

- **Show only what you need:** the **Sections** menu hides or shows each section and remembers the choice.
- **Compact view:** `?view=compact` shows one gauge per model (weekly ring, 5-hour fill).
- **Optional tray icon:** opens the compact view from the Windows tray (macOS experimental). See [tray/README.md](tray/README.md); it has its own dependencies.

## Quick Start

```bash
git clone https://github.com/ilovemy909-creator/ai-usage-dashboard.git
cd ai-usage-dashboard
python3 server.py
```

Open **http://localhost:8080** in your browser.

For a friendlier bookmark, **http://ai-usage.localhost:8080** also works in Chrome, Edge and Firefox. Safari may not open it, so use `localhost` there.

### Optional CLI flags

```bash
python3 server.py --port 8080 --interval 300 --config config.json
```

To run a single collection pass without starting the web server:

```bash
python3 collector.py --once
```

## Supported Providers

Installed providers are detected automatically (no configuration needed):

| Provider | CLI Command | Install |
| --- | --- | --- |
| **Claude Code** | `ccusage json` | `uv tool install ccusage` (requires Claude Code login) |
| **Google Antigravity** | `agy usage --json` | Antigravity CLI v1.5.22+ |
| **OpenAI Codex** | `codex-status-json` | Optional community helper for Codex CLI |
| **Any other tool** | Custom command via `config.json` | See [Custom Providers](#custom-providers) below |

### Custom Providers (`config.json`)

Copy `config.example.json` to `config.json` to disable built-in providers or add any CLI/script that prints a JSON array of limits:

```json
{
  "disabled_providers": [],
  "custom_providers": [
    {
      "id": "my-ai-tool",
      "name": "My AI Tool",
      "command": ["python3", "my_provider.py"],
      "enabled": true,
      "optional": true
    }
  ]
}
```

Your command should print JSON in this shape (either a bare array or `{"limits": [...]}`):

```json
[
  {
    "label": "All models",
    "window": "weekly",
    "percent_used": 42,
    "resets_at": "2026-12-26T00:00:00Z"
  },
  {
    "label": "Session",
    "window": "5h",
    "remaining_percent": 75,
    "resets_at": "2026-12-19T23:00:00Z"
  }
]
```

## Auto-Start at Login

### Windows (native `pythonw.exe`)

1. Open **Task Scheduler** (`Win + R` → `taskschd.msc`) → **Create Basic Task…** → trigger **When I log on**.
2. Action **Start a program**:
   - **Program/script:** `pythonw.exe`
   - **Add arguments:** `server.py`
   - **Start in:** path to your `ai-usage-dashboard` folder
3. Under **Conditions** / **Settings**, uncheck the AC-power restriction and 3-day execution time limit.

### Windows + WSL Ubuntu

Run this in Windows PowerShell (adjusting the path to your clone):

```powershell
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\conhost.exe" `
  -Argument '--headless wsl.exe -d Ubuntu -- python3 /home/<user>/ai-usage-dashboard/server.py'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$trigger.Delay = 'PT30S'
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
  -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'AI Usage Dashboard' -Action $action -Trigger $trigger `
  -Settings $settings -Principal $principal -Force
```

### macOS (`launchd`)

Create `~/Library/LaunchAgents/com.local.ai-usage-dashboard.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.local.ai-usage-dashboard</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string>
    <string>/path/to/ai-usage-dashboard/server.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict></plist>
```

Load it with `launchctl load ~/Library/LaunchAgents/com.local.ai-usage-dashboard.plist`.

### Linux (`systemd` user service)

Create `~/.config/systemd/user/ai-usage-dashboard.service`:

```ini
[Unit]
Description=Local AI Usage Dashboard

[Service]
ExecStart=/usr/bin/python3 /path/to/ai-usage-dashboard/server.py
Restart=on-failure

[Install]
WantedBy=default.target
```

Enable it with `systemctl --user enable --now ai-usage-dashboard.service`.

## Uninstall

Deleting the project folder also deletes your usage history (`data/`) and any `config.json`. Your AI CLIs are not affected.

### Tray icon (if installed)

1. Right-click the icon → **Quit**.
2. Windows: remove its shortcut from the folder opened by `Win + R` → `shell:startup`, if you added one.
3. Delete the folder you ran the tray from, including its `.venv`.
4. Delete its saved settings: `%LOCALAPPDATA%\ai-usage-tray` (Windows) or `~/.cache/ai-usage-tray` (macOS).

### Dashboard on Windows (native or WSL)

In **Task Scheduler**, end and delete the task you created. For the WSL setup above, in PowerShell (as administrator if refused):

```powershell
Stop-ScheduledTask -TaskName 'AI Usage Dashboard'
Unregister-ScheduledTask -TaskName 'AI Usage Dashboard'
```

If the page still loads, restart the PC. Then delete the project folder.

### Dashboard on macOS

```bash
launchctl unload ~/Library/LaunchAgents/com.local.ai-usage-dashboard.plist
rm ~/Library/LaunchAgents/com.local.ai-usage-dashboard.plist
```

Then delete the project folder.

### Dashboard on Linux

```bash
systemctl --user disable --now ai-usage-dashboard.service
rm ~/.config/systemd/user/ai-usage-dashboard.service
systemctl --user daemon-reload
```

Then delete the project folder.

If you never set up auto-start, just stop `server.py` with `Ctrl + C` and delete the folder.

## License

[MIT](LICENSE)
