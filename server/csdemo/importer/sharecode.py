"""CS2 / CS:GO match share codes (``CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx``).

A share code is an 18-byte little-endian record written in base 57, least
significant character first::

    bytes 0..7   matchid    (uint64)
    bytes 8..15  outcomeid  (uint64, a.k.a. reservationid)
    bytes 16..17 token      (uint16, a.k.a. tv port)

These three values are exactly what the Game Coordinator's
``CMsgGCCStrike15_v2_MatchListRequestFullGameInfo`` takes.  Same algorithm as
csgo-sharecode (MIT, akiver) and globaloffensive-sharecode.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DICTIONARY = "ABCDEFGHJKLMNOPQRSTUVWXYZabcdefhijkmnopqrstuvwxyz23456789"
_BASE = len(DICTIONARY)  # 57
_CHARS = 25
_BYTES = 18
SHARE_CODE_RE = re.compile(rf"^CSGO(-[{DICTIONARY}]{{5}}){{5}}$")
_LOOSE_RE = re.compile(rf"CSGO(?:-?[{DICTIONARY}]{{5}}){{5}}")


class InvalidShareCode(ValueError):
    pass


@dataclass(frozen=True)
class MatchShareCode:
    match_id: int
    outcome_id: int
    token: int


def normalize(text: str) -> str:
    """Extract and canonicalise a share code from user input (also accepts
    ``steam://rungame/730/.../+csgo_download_match%20CSGO-...`` links)."""
    m = _LOOSE_RE.search(text.strip().replace("%20", " "))
    if not m:
        raise InvalidShareCode("not a match share code (expected CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx)")
    chars = m.group(0)[4:].replace("-", "")
    return "CSGO-" + "-".join(chars[i : i + 5] for i in range(0, _CHARS, 5))


def decode(share_code: str) -> MatchShareCode:
    code = normalize(share_code)
    big = 0
    for ch in reversed(code[5:].replace("-", "")):
        big = big * _BASE + DICTIONARY.index(ch)
    if big >= 1 << (8 * _BYTES):
        raise InvalidShareCode("share code out of range")
    raw = big.to_bytes(_BYTES, "big")
    return MatchShareCode(
        match_id=int.from_bytes(raw[0:8], "little"),
        outcome_id=int.from_bytes(raw[8:16], "little"),
        token=int.from_bytes(raw[16:18], "little"),
    )


def encode(match_id: int, outcome_id: int, token: int) -> str:
    raw = match_id.to_bytes(8, "little") + outcome_id.to_bytes(8, "little") + (token & 0xFFFF).to_bytes(2, "little")
    big = int.from_bytes(raw, "big")
    chars = []
    for _ in range(_CHARS):
        big, rem = divmod(big, _BASE)
        chars.append(DICTIONARY[rem])
    s = "".join(chars)
    return "CSGO-" + "-".join(s[i : i + 5] for i in range(0, _CHARS, 5))


def is_valid(share_code: str) -> bool:
    try:
        decode(share_code)
        return True
    except InvalidShareCode:
        return False
