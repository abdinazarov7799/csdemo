"""Authentication hook.

MVP: no authentication – the instance is meant to run on a private network.

TODO(phase 2): Steam OpenID login with an allowlist.
  * GET /api/auth/steam -> redirect to https://steamcommunity.com/openid/login
    (openid.mode=checkid_setup, return_to=/api/auth/steam/callback).
  * callback: verify the assertion with openid.mode=check_authentication,
    extract the SteamID64 from openid.claimed_id, reject it unless it is in
    CSDEMO_ALLOWED_STEAMIDS, then set a signed session cookie.
  * ``current_user`` below then reads/validates that cookie and raises 401.
Every router already depends on ``current_user``, so only this function needs
to change.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request


@dataclass
class User:
    steamid: str | None
    anonymous: bool = True


async def current_user(request: Request) -> User:
    # TODO(phase 2): validate session cookie + Steam allowlist, raise HTTPException(401).
    return User(steamid=None, anonymous=True)
