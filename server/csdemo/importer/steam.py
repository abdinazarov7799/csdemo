"""Clients for the Steam Web API (share-code chain) and the internal steam-gc service."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from .config import get_import_settings

log = logging.getLogger("csdemo.importer.steam")


class SteamApiError(RuntimeError):
    """``fatal`` errors need the user to fix their settings; others are retried next run."""

    def __init__(self, message: str, *, status: int | None = None, fatal: bool = False):
        super().__init__(message)
        self.status = status
        self.fatal = fatal


def next_share_code(client: httpx.Client, *, api_key: str, steamid: str, auth_code: str, known_code: str) -> str | None:
    """One ICSGOPlayers_730/GetNextMatchSharingCode call.  None = no newer match yet.

    Status codes per Valve's documentation:
    https://developer.valvesoftware.com/wiki/Counter-Strike:_Global_Offensive_Access_Match_History
    """
    url = get_import_settings().steam_web_api_url.rstrip("/") + "/ICSGOPlayers_730/GetNextMatchSharingCode/v1"
    params = {"key": api_key, "steamid": steamid, "steamidkey": auth_code, "knowncode": known_code}
    try:
        r = client.get(url, params=params, timeout=20)
    except httpx.HTTPError as e:
        raise SteamApiError(f"Steam Web API unreachable: {type(e).__name__}") from None
    if r.status_code == 202:
        return None
    if r.status_code == 200:
        try:
            code = (r.json().get("result") or {}).get("nextcode")
        except ValueError:
            raise SteamApiError("Steam Web API returned invalid JSON", status=200) from None
        return code if code and code != "n/a" else None
    if r.status_code == 403:
        raise SteamApiError(
            "Steam rejected the request (403): wrong game authentication code or STEAM_WEB_API_KEY",
            status=403,
            fatal=True,
        )
    if r.status_code == 412:
        raise SteamApiError(
            "Steam rejected the known share code (412): it is invalid, not yours, or older than ~1 month. "
            "Enter a share code of a recent match.",
            status=412,
            fatal=True,
        )
    if r.status_code in (429, 503):
        raise SteamApiError(f"Steam rate limit ({r.status_code}); will retry later", status=r.status_code)
    raise SteamApiError(f"Steam Web API error HTTP {r.status_code}", status=r.status_code)


class SteamGcError(RuntimeError):
    def __init__(self, message: str, *, code: str = "error", retry: bool = True):
        super().__init__(message)
        self.code = code
        self.retry = retry


@dataclass
class GcMatch:
    share_code: str
    match_id: str
    demo_url: str | None
    match_time: int | None
    game_type: str | None
    raw: dict


class SteamGcClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, client: httpx.Client | None = None):
        s = get_import_settings()
        self.base_url = (base_url or s.steam_gc_url).rstrip("/")
        self.token = token if token is not None else s.steam_gc_token
        self._client = client

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        client = self._client or httpx.Client(trust_env=False)
        try:
            return client.request(method, self.base_url + path, headers=self._headers(), **kw)
        except httpx.HTTPError as e:
            raise SteamGcError(f"steam-gc service unreachable ({type(e).__name__})", code="unreachable") from None
        finally:
            if self._client is None:
                client.close()

    def health(self) -> dict:
        try:
            r = self._request("GET", "/health", timeout=5)
            return r.json()
        except (SteamGcError, ValueError) as e:
            return {"ok": False, "configured": False, "state": "unreachable", "error": str(e)}

    def resolve(self, share_code: str) -> GcMatch:
        """Ask the Game Coordinator (through steam-gc) for the match info of a share code."""
        r = self._request("POST", "/v1/resolve", json={"share_code": share_code}, timeout=120)
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code != 200:
            code = body.get("error") or f"http_{r.status_code}"
            msg = body.get("message") or code
            if code == "not_configured":
                raise SteamGcError("steam-gc is not configured (no Steam bot account)", code=code)
            if code == "match_not_found":
                raise SteamGcError(f"Game Coordinator has no data for this match: {msg}", code=code, retry=False)
            if r.status_code == 400:
                raise SteamGcError(f"steam-gc rejected the request: {msg}", code=code, retry=False)
            raise SteamGcError(f"steam-gc error: {msg}", code=code)
        return GcMatch(
            share_code=share_code,
            match_id=str(body.get("match_id") or ""),
            demo_url=body.get("demo_url") or None,
            match_time=body.get("match_time"),
            game_type=body.get("game_type"),
            raw=body,
        )
