"""Pluggable local AI usage collector.

Polls installed AI coding CLIs in parallel (30s timeout each) and atomically
writes data/usage.json plus a 53-week rolling data/history.json.

Built-in auto-detected providers:
  - Claude Code      (`ccusage json`)
  - Google Antigravity (`agy usage --json`)
  - OpenAI Codex     (`codex-status-json`)
  - Custom providers via optional config.json

Python 3.11+ standard library only. Zero credentials stored or read.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
from typing import Any, Callable

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
USAGE_FILE = DATA_DIR / "usage.json"
HISTORY_FILE = DATA_DIR / "history.json"
DEFAULT_CONFIG_FILE = BASE_DIR / "config.json"

INTERVAL_SECONDS = 300
COMMAND_TIMEOUT_SECONDS = 30
HISTORY_RETENTION_SECONDS = 7 * 24 * 3600
WEEKLY_RETENTION_WEEKS = 53
FIVE_HOUR_SECONDS = 5 * 3600
WEEKLY_SECONDS = 7 * 24 * 3600


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _format_iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_timestamp(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and value > 0:
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_resets_in(reset_dt: datetime | None, now: datetime) -> str:
    if reset_dt is None:
        return ""
    total_seconds = int((reset_dt - now).total_seconds())
    if total_seconds <= 0:
        return "now"
    minutes = (total_seconds + 59) // 60
    days, rem_min = divmod(minutes, 24 * 60)
    hours, mins = divmod(rem_min, 60)
    if days > 0:
        return f"{days}d {hours}h" if hours else f"{days}d"
    if hours > 0:
        return f"{hours}h {mins}m" if mins else f"{hours}h"
    return f"{mins}m"


def _clamp_percent(value: float) -> int | float:
    clamped = max(0.0, min(100.0, float(value)))
    rounded = round(clamped, 1)
    return int(rounded) if rounded.is_integer() else rounded


def _resolve_command(name: str, env_override: str | None = None) -> str | None:
    if env_override:
        override = os.environ.get(env_override)
        if override is not None:
            override = override.strip()
            if not override:
                return None
            return shutil.which(override) if os.sep not in override else (
                override if Path(override).is_file() else None
            )

    if os.sep in name:
        return name if Path(name).is_file() else None

    search_dirs: list[str] = []
    existing_path = os.environ.get("PATH", "")
    if existing_path:
        search_dirs.append(existing_path)

    home = Path.home()
    for extra in (home / ".local" / "bin", home / ".cargo" / "bin", home / "bin"):
        extra_str = str(extra)
        if extra.is_dir() and extra_str not in existing_path.split(os.pathsep):
            search_dirs.append(extra_str)

    return shutil.which(name, path=os.pathsep.join(search_dirs))


def _run_cli(cmd: list[str], timeout: int = COMMAND_TIMEOUT_SECONDS) -> tuple[int, str, str]:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(cmd, **kwargs)
    return result.returncode, result.stdout or "", result.stderr or ""


def _summarize_error(returncode: int, stdout: str, stderr: str, fallback: str) -> str:
    for stream in (stderr, stdout):
        for line in stream.splitlines():
            cleaned = line.strip()
            if cleaned:
                return cleaned[:240]
    return f"{fallback} (exit code {returncode})"


def _normalize_window(raw_window: str | None, window_seconds: int | None) -> tuple[str, int | None]:
    lower = str(raw_window or "").lower()
    if "week" in lower or "7d" in lower or "7-day" in lower or (window_seconds and window_seconds >= WEEKLY_SECONDS):
        return "weekly", window_seconds or WEEKLY_SECONDS
    if "5h" in lower or "5-hour" in lower or "five" in lower or "session" in lower or (
        window_seconds and window_seconds <= FIVE_HOUR_SECONDS
    ):
        return "5h", window_seconds or FIVE_HOUR_SECONDS
    return "5h", window_seconds


def _make_limit(
    label: str,
    window: str,
    percent_used: float,
    reset_dt: datetime | None,
    now: datetime,
    window_seconds: int | None = None,
) -> dict[str, Any]:
    norm_window, norm_seconds = _normalize_window(window, window_seconds)
    return {
        "label": label,
        "window": norm_window,
        "percent_used": _clamp_percent(percent_used),
        "resets_at": _format_iso_utc(reset_dt) if reset_dt else None,
        "resets_in": _format_resets_in(reset_dt, now),
        "window_seconds": norm_seconds,
    }


def _provider_result(
    provider_id: str,
    name: str,
    status: str,
    *,
    error: str | None = None,
    limits: list[dict[str, Any]] | None = None,
    raw: str = "",
) -> dict[str, Any]:
    return {
        "id": provider_id,
        "name": name,
        "status": status,
        "error": error,
        "limits": limits or [],
        "raw": raw,
    }


def collect_claude(now: datetime | None = None) -> dict[str, Any]:
    now = now or _now_utc()
    binary = _resolve_command("ccusage", "CCUSAGE_BIN")
    if not binary:
        return _provider_result(
            "claude",
            "Claude Code",
            "not_installed",
            error="ccusage CLI not found (install with: uv tool install ccusage)",
        )

    try:
        returncode, stdout, stderr = _run_cli([binary, "json"])
    except subprocess.TimeoutExpired:
        return _provider_result(
            "claude",
            "Claude Code",
            "error",
            error=f"ccusage timed out after {COMMAND_TIMEOUT_SECONDS}s",
        )
    except OSError as exc:
        return _provider_result("claude", "Claude Code", "error", error=f"Failed to run ccusage: {exc}")

    payload: dict[str, Any] | None = None
    if stdout.strip():
        try:
            parsed = json.loads(stdout)
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = None

    if payload is None:
        return _provider_result(
            "claude",
            "Claude Code",
            "error",
            error=_summarize_error(returncode, stdout, stderr, "ccusage returned invalid JSON"),
        )

    raw_status = str(payload.get("status", "")).lower()
    raw_error = payload.get("error")
    if returncode != 0 or raw_error or raw_status in {"error", "unavailable"}:
        message = str(raw_error) if raw_error else _summarize_error(
            returncode, stdout, stderr, f"ccusage reported status '{raw_status or 'error'}'"
        )
        return _provider_result("claude", "Claude Code", "error", error=message[:240])

    raw_windows = payload.get("windows")
    if not isinstance(raw_windows, list) or not raw_windows:
        return _provider_result("claude", "Claude Code", "error", error="ccusage returned no usage windows")

    limits: list[dict[str, Any]] = []
    for item in raw_windows:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        scope = item.get("scope")
        scope_text = str(scope).strip() if scope else ""
        used_pct = item.get("used_pct")
        if used_pct is None:
            used_pct = item.get("percent")
        if used_pct is None:
            continue

        seconds = item.get("seconds")
        win_sec = int(seconds) if isinstance(seconds, (int, float)) and seconds > 0 else None
        norm_window, norm_sec = _normalize_window(name, win_sec)
        reset_dt = _parse_iso_timestamp(item.get("resets_at"))

        if norm_window == "weekly":
            label = scope_text.capitalize() if scope_text else "All models"
        else:
            label = scope_text.capitalize() if scope_text else "Session"

        limits.append(_make_limit(label, norm_window, float(used_pct), reset_dt, now, norm_sec))

    if not limits:
        return _provider_result(
            "claude", "Claude Code", "error", error="Could not parse usage windows from ccusage"
        )

    return _provider_result("claude", "Claude Code", "ok", limits=limits)


def _parse_agy_text_fallback(text: str, now: datetime) -> list[dict[str, Any]]:
    limits: list[dict[str, Any]] = []
    tsv_pattern = re.compile(
        r"^(?P<group>[^\t]+?)\t(?P<bucket>[^\t]+?)\t(?P<pct>\d+(?:\.\d+)?)%(?:\t(?P<reset>[^\t]*))?$"
    )
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = tsv_pattern.match(line)
        if not match:
            continue
        group = match.group("group").strip()
        bucket = match.group("bucket").strip()
        pct_val = float(match.group("pct"))
        is_remaining = "remaining" in bucket.lower()
        percent_used = 100.0 - pct_val if is_remaining else pct_val
        reset_dt = _parse_iso_timestamp((match.group("reset") or "").strip())
        norm_window, norm_sec = _normalize_window(bucket, None)
        limits.append(_make_limit(group, norm_window, percent_used, reset_dt, now, norm_sec))
    return limits


def _parse_agy_json(payload: dict[str, Any], now: datetime) -> tuple[list[dict[str, Any]], str]:
    raw_text = str(payload.get("response") or "").strip()
    groups = payload.get("command", {}).get("data", {}).get("groups", [])
    limits: list[dict[str, Any]] = []

    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            group_name = str(group.get("name") or "Antigravity").strip()
            buckets = group.get("buckets")
            if not isinstance(buckets, list):
                continue
            for bucket in buckets:
                if not isinstance(bucket, dict):
                    continue
                rem = bucket.get("remaining_fraction")
                if rem is None:
                    continue
                try:
                    rem_float = float(rem)
                except (TypeError, ValueError):
                    continue
                window_key = str(bucket.get("window") or bucket.get("name") or "")
                norm_window, norm_sec = _normalize_window(window_key, None)
                reset_dt = _parse_iso_timestamp(bucket.get("reset_time"))
                limits.append(
                    _make_limit(group_name, norm_window, (1.0 - rem_float) * 100.0, reset_dt, now, norm_sec)
                )

    if not limits and raw_text:
        limits = _parse_agy_text_fallback(raw_text, now)

    return limits, raw_text


def collect_antigravity(now: datetime | None = None) -> dict[str, Any]:
    now = now or _now_utc()
    binary = _resolve_command("agy", "AGY_BIN")
    if not binary:
        return _provider_result(
            "antigravity",
            "Antigravity",
            "not_installed",
            error="Antigravity CLI (agy) not found",
        )

    try:
        returncode, stdout, stderr = _run_cli([binary, "usage", "--json"])
    except subprocess.TimeoutExpired:
        return _provider_result(
            "antigravity",
            "Antigravity",
            "error",
            error=f"agy usage timed out after {COMMAND_TIMEOUT_SECONDS}s",
        )
    except OSError as exc:
        return _provider_result("antigravity", "Antigravity", "error", error=f"Failed to run agy usage: {exc}")

    raw_output = stdout.strip()
    if returncode != 0:
        return _provider_result(
            "antigravity",
            "Antigravity",
            "error",
            error=_summarize_error(returncode, stdout, stderr, "agy usage failed"),
            raw=(stdout or stderr).strip()[:2000],
        )

    if raw_output:
        try:
            payload = json.loads(raw_output)
        except json.JSONDecodeError:
            payload = None

        if isinstance(payload, dict):
            agy_status = str(payload.get("status") or "").upper()
            if agy_status and agy_status != "SUCCESS":
                return _provider_result(
                    "antigravity",
                    "Antigravity",
                    "error",
                    error=f"agy usage returned status '{agy_status}'",
                    raw=str(payload.get("response") or raw_output)[:2000],
                )
            limits, raw_summary = _parse_agy_json(payload, now)
            return _provider_result(
                "antigravity",
                "Antigravity",
                "ok",
                limits=limits,
                raw=(raw_summary or raw_output)[:2000],
            )

        limits = _parse_agy_text_fallback(raw_output, now)
        return _provider_result("antigravity", "Antigravity", "ok", limits=limits, raw=raw_output[:2000])

    return _provider_result(
        "antigravity",
        "Antigravity",
        "error",
        error="agy usage returned empty output",
        raw=stderr.strip()[:2000],
    )


def _parse_codex_json(payload: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    limits: list[dict[str, Any]] = []
    buckets = payload.get("buckets")
    if isinstance(buckets, list):
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            bucket_name = str(bucket.get("name") or "").strip()
            label = "Codex" if not bucket_name or bucket_name.lower() == "default" else bucket_name
            entries = bucket.get("limits")
            if not isinstance(entries, list):
                continue
            for item in entries:
                if not isinstance(item, dict):
                    continue
                used = item.get("used_percent")
                if used is None:
                    used = item.get("percent_used")
                if used is None and item.get("remaining_percent") is not None:
                    used = 100.0 - float(item["remaining_percent"])
                if used is None:
                    continue
                kind = str(item.get("kind") or item.get("window") or "")
                norm_window, norm_sec = _normalize_window(kind, item.get("window_seconds"))
                reset_raw = item.get("reset_at_unix") or item.get("resets_at") or item.get("reset_time")
                reset_dt = _parse_iso_timestamp(reset_raw)
                limits.append(_make_limit(label, norm_window, float(used), reset_dt, now, norm_sec))
    return limits


def collect_codex(now: datetime | None = None) -> dict[str, Any]:
    now = now or _now_utc()
    binary = _resolve_command("codex-status-json", "CODEX_STATUS_BIN")
    if not binary:
        return _provider_result(
            "codex",
            "OpenAI Codex",
            "not_installed",
            error="codex-status-json CLI not found",
        )

    try:
        returncode, stdout, stderr = _run_cli([binary])
    except subprocess.TimeoutExpired:
        return _provider_result(
            "codex",
            "OpenAI Codex",
            "error",
            error=f"codex-status-json timed out after {COMMAND_TIMEOUT_SECONDS}s",
        )
    except OSError as exc:
        return _provider_result("codex", "OpenAI Codex", "error", error=f"Failed to run codex-status-json: {exc}")

    if returncode != 0:
        return _provider_result(
            "codex",
            "OpenAI Codex",
            "error",
            error=_summarize_error(returncode, stdout, stderr, "codex-status-json failed"),
            raw=(stdout or stderr).strip()[:2000],
        )

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        return _provider_result(
            "codex",
            "OpenAI Codex",
            "error",
            error="codex-status-json returned invalid JSON",
            raw=stdout.strip()[:2000],
        )

    if not isinstance(payload, dict):
        return _provider_result("codex", "OpenAI Codex", "error", error="Unexpected JSON shape from codex-status-json")

    limits = _parse_codex_json(payload, now)
    return _provider_result("codex", "OpenAI Codex", "ok", limits=limits, raw=stdout.strip()[:2000])


def collect_custom_provider(spec: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Run a user-defined CLI from config.json returning a JSON list of limits."""
    now = now or _now_utc()
    provider_id = re.sub(r"[^a-z0-9_-]+", "-", str(spec.get("id") or spec.get("name") or "custom").lower()).strip("-") or "custom"
    name = str(spec.get("name") or provider_id).strip()
    raw_cmd = spec.get("command")
    if isinstance(raw_cmd, str):
        cmd_parts = shlex.split(raw_cmd)
    elif isinstance(raw_cmd, list) and all(isinstance(p, str) for p in raw_cmd):
        cmd_parts = list(raw_cmd)
    else:
        return _provider_result(provider_id, name, "error", error="Invalid 'command' in config.json")

    if not cmd_parts:
        return _provider_result(provider_id, name, "error", error="Empty 'command' in config.json")

    resolved_bin = _resolve_command(cmd_parts[0])
    if not resolved_bin:
        return _provider_result(
            provider_id,
            name,
            "not_installed" if spec.get("optional", False) else "error",
            error=f"Command '{cmd_parts[0]}' not found",
        )

    cmd = [resolved_bin, *cmd_parts[1:]]
    timeout = int(spec.get("timeout", COMMAND_TIMEOUT_SECONDS))
    try:
        returncode, stdout, stderr = _run_cli(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return _provider_result(provider_id, name, "error", error=f"Timed out after {timeout}s")
    except OSError as exc:
        return _provider_result(provider_id, name, "error", error=f"Failed to run command: {exc}")

    if returncode != 0:
        return _provider_result(
            provider_id,
            name,
            "error",
            error=_summarize_error(returncode, stdout, stderr, "Custom provider failed"),
            raw=(stdout or stderr).strip()[:2000],
        )

    try:
        parsed = json.loads(stdout)
    except json.JSONDecodeError:
        return _provider_result(
            provider_id,
            name,
            "error",
            error="Custom provider returned invalid JSON",
            raw=stdout.strip()[:2000],
        )

    raw_items = parsed.get("limits") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_items, list):
        return _provider_result(
            provider_id,
            name,
            "error",
            error="Custom provider JSON must be a list or {\"limits\": [...]}",
            raw=stdout.strip()[:2000],
        )

    limits: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        used = item.get("percent_used")
        if used is None:
            used = item.get("used_pct")
        if used is None:
            used = item.get("percent")
        if used is None and item.get("remaining_percent") is not None:
            used = 100.0 - float(item["remaining_percent"])
        if used is None:
            continue
        label = str(item.get("label") or item.get("name") or name).strip()
        win = str(item.get("window") or "weekly")
        win_sec = item.get("window_seconds")
        win_sec_int = int(win_sec) if isinstance(win_sec, (int, float)) and win_sec > 0 else None
        reset_dt = _parse_iso_timestamp(item.get("resets_at") or item.get("reset_time"))
        limits.append(_make_limit(label, win, float(used), reset_dt, now, win_sec_int))

    return _provider_result(provider_id, name, "ok", limits=limits, raw=stdout.strip()[:2000])


BUILTIN_COLLECTORS: list[tuple[str, Callable[[datetime | None], dict[str, Any]]]] = [
    ("claude", collect_claude),
    ("antigravity", collect_antigravity),
    ("codex", collect_codex),
]


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or DEFAULT_CONFIG_FILE
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(data, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".usage-", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _week_start_key(dt: datetime) -> str:
    monday_ts = dt.timestamp() - dt.weekday() * 86400
    return datetime.fromtimestamp(monday_ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _extract_weekly_series(snapshot: dict[str, Any]) -> dict[str, int | float]:
    weekly_vals: dict[str, int | float] = {}
    providers = snapshot.get("providers")
    if not isinstance(providers, list):
        return weekly_vals
    for provider in providers:
        if not isinstance(provider, dict) or provider.get("status") != "ok":
            continue
        pname = str(provider.get("name") or provider.get("id") or "Provider").strip()
        for limit in provider.get("limits", []):
            if not isinstance(limit, dict):
                continue
            if limit.get("window") == "weekly" and isinstance(limit.get("percent_used"), (int, float)):
                label = str(limit.get("label") or "All models").strip()
                weekly_vals[f"{pname} · {label}"] = limit["percent_used"]
    return weekly_vals


def append_history(
    snapshot: dict[str, Any],
    history_path: Path = HISTORY_FILE,
    retention_seconds: int = HISTORY_RETENTION_SECONDS,
) -> None:
    weekly_vals = _extract_weekly_series(snapshot)
    if not weekly_vals:
        return

    existing_points: list[dict[str, Any]] = []
    existing_weekly: dict[str, dict[str, int | float]] = {}
    if history_path.is_file():
        try:
            loaded = json.loads(history_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                if isinstance(loaded.get("points"), list):
                    existing_points = [p for p in loaded["points"] if isinstance(p, dict)]
                if isinstance(loaded.get("weekly"), dict):
                    existing_weekly = {
                        str(k): {
                            str(mk): mv
                            for mk, mv in v.items()
                            if isinstance(mv, (int, float))
                        }
                        for k, v in loaded["weekly"].items()
                        if isinstance(v, dict)
                    }
        except (OSError, json.JSONDecodeError, ValueError):
            existing_points = []
            existing_weekly = {}

    now_dt = _parse_iso_timestamp(snapshot.get("updated")) or _now_utc()
    cutoff_ts = now_dt.timestamp() - retention_seconds

    pruned_points: list[dict[str, Any]] = []
    for item in existing_points:
        ts = _parse_iso_timestamp(item.get("t"))
        if ts is not None and ts.timestamp() >= cutoff_ts:
            pruned_points.append(item)

    point = {"t": snapshot.get("updated"), "weekly": weekly_vals}
    if pruned_points and pruned_points[-1].get("t") == point["t"]:
        pruned_points[-1] = point
    else:
        pruned_points.append(point)

    week_key = _week_start_key(now_dt)
    merged_week = dict(existing_weekly.get(week_key, {}))
    for model_key, val in weekly_vals.items():
        prev = merged_week.get(model_key)
        merged_week[model_key] = val if prev is None else max(prev, val)
    existing_weekly[week_key] = merged_week

    weekly_cutoff = _week_start_key(
        datetime.fromtimestamp(
            now_dt.timestamp() - WEEKLY_RETENTION_WEEKS * 7 * 86400, tz=timezone.utc
        )
    )
    pruned_weekly = {
        k: existing_weekly[k]
        for k in sorted(existing_weekly)
        if k >= weekly_cutoff
    }

    write_json_atomic(history_path, {"points": pruned_points, "weekly": pruned_weekly})


def collect_once(
    output_path: Path = USAGE_FILE,
    history_path: Path | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    now = _now_utc()
    config = load_config(config_path)
    disabled = {str(x).lower() for x in config.get("disabled_providers", []) if isinstance(x, str)}
    custom_specs = [
        spec for spec in config.get("custom_providers", []) if isinstance(spec, dict) and spec.get("enabled", True)
    ]

    jobs: list[Callable[[], dict[str, Any]]] = []
    for pid, fn in BUILTIN_COLLECTORS:
        if pid not in disabled:
            jobs.append(lambda f=fn: f(now))
    for spec in custom_specs:
        jobs.append(lambda s=spec: collect_custom_provider(s, now))

    providers: list[dict[str, Any]] = []
    if jobs:
        with ThreadPoolExecutor(max_workers=min(6, len(jobs))) as pool:
            futures = [pool.submit(job) for job in jobs]
            providers = [f.result() for f in futures]

    snapshot = {
        "updated": _format_iso_utc(_now_utc()),
        "providers": providers,
    }
    write_json_atomic(output_path, snapshot)
    resolved_history = history_path if history_path is not None else output_path.parent / "history.json"
    append_history(snapshot, history_path=resolved_history)
    return snapshot


def run_loop(
    interval_seconds: int = INTERVAL_SECONDS,
    stop_event: threading.Event | None = None,
    output_path: Path = USAGE_FILE,
    config_path: Path | None = None,
) -> None:
    stop = stop_event or threading.Event()
    while not stop.is_set():
        try:
            collect_once(output_path=output_path, config_path=config_path)
        except Exception as exc:  # pragma: no cover - defensive loop guard
            print(f"[collector] unexpected error: {exc}", flush=True)
        if stop.wait(interval_seconds):
            break


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect local AI usage quotas.")
    parser.add_argument("--once", action="store_true", help="Run a single collection pass and exit.")
    parser.add_argument(
        "--interval",
        type=int,
        default=INTERVAL_SECONDS,
        help=f"Collection interval in seconds (default: {INTERVAL_SECONDS}).",
    )
    parser.add_argument("--config", type=Path, default=None, help="Optional path to config.json.")
    args = parser.parse_args()

    if args.once:
        collect_once(config_path=args.config)
        return

    try:
        run_loop(interval_seconds=max(10, args.interval), config_path=args.config)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
