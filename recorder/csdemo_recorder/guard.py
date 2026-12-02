"""'Is the owner playing?' guard. The recorder never runs while CS2 is in use by someone else.

Checks, any of which makes the recorder wait and retry later (never kill):
  1. a cs2.exe (or other configured game process) is running that the recorder
     did not start (pid + create time not in the ProcessRegistry);
  2. optional: Steam on this PC is logged into an account other than the
     recorder account (RECORDER_STEAM_ACCOUNT_ID; registry ActiveProcess\\ActiveUser);
  3. optional: the owner's main account is in-game in CS2 according to the Steam
     Web API (RECORDER_OWNER_STEAMID + RECORDER_STEAM_WEB_API_KEY);
  4. optional: the PC had keyboard/mouse input in the last RECORDER_MIN_IDLE_MINUTES.
"""

from __future__ import annotations

import logging
import sys

import httpx
import psutil

from .config import RecorderSettings
from .procs import ProcessRegistry

log = logging.getLogger("csdemo_recorder.guard")
STEAMID64_BASE = 76561197960265728
CS2_APPID = "730"


def account_id(value: str) -> int | None:
    """SteamID64 or 32-bit account id -> account id."""
    v = value.strip()
    if not v.isdigit():
        return None
    n = int(v)
    return n - STEAMID64_BASE if n >= STEAMID64_BASE else n


def foreign_game_processes(names: set[str], registry: ProcessRegistry) -> list[tuple[int, str]]:
    found = []
    for p in psutil.process_iter(["pid", "name", "create_time"]):
        name = (p.info.get("name") or "").lower()
        if name in names and not registry.owns(p.info["pid"], p.info.get("create_time")):
            found.append((p.info["pid"], name))
    return found


def steam_active_account() -> int | None:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as k:
            value, _ = winreg.QueryValueEx(k, "ActiveUser")
            return int(value) or None
    except OSError:
        return None


def idle_seconds() -> float | None:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0


def owner_in_game(api_key: str, steamid: str) -> bool:
    try:
        r = httpx.get(
            "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/",
            params={"key": api_key, "steamids": steamid},
            timeout=10,
        )
        players = r.json().get("response", {}).get("players", [])
        return bool(players) and players[0].get("gameid") == CS2_APPID
    except (httpx.HTTPError, ValueError):
        log.warning("Steam Web API check failed; assuming the owner is not playing", exc_info=True)
        return False


def busy_reason(cfg: RecorderSettings, registry: ProcessRegistry) -> str | None:
    """Why recording must not start now (None = go ahead)."""
    foreign = foreign_game_processes(cfg.game_names, registry)
    if foreign:
        pid, name = foreign[0]
        return f"{name} is running (pid {pid}) and was not started by the recorder - the owner is probably playing"
    want = account_id(cfg.steam_account_id) if cfg.steam_account_id else None
    if want is not None:
        active = steam_active_account()
        if active is not None and active != want:
            return f"Steam is logged into account {active}, not the recorder account {want}"
    if cfg.owner_steamid and cfg.steam_web_api_key and owner_in_game(cfg.steam_web_api_key, cfg.owner_steamid):
        return "the owner's Steam account is in-game in CS2"
    if cfg.min_idle_minutes > 0:
        idle = idle_seconds()
        if idle is not None and idle < cfg.min_idle_minutes * 60:
            return f"the PC is in use (last input {int(idle)} s ago)"
    return None
