"""Bot handlers and the clip notification job (DB access is synchronous SQLAlchemy in threads)."""

from __future__ import annotations

import asyncio
import logging
from datetime import timezone

from aiogram import Bot, Dispatcher, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import FSInputFile, Message
from sqlalchemy import select

from csdemo.api.db import get_sessionmaker
from csdemo.api.models import Match, utcnow
from csdemo.api.models_clips import Clip, TelegramLink, TelegramLinkCode
from csdemo.clips.service import clip_file_path

from .config import get_bot_settings

log = logging.getLogger("csdemo.bot")

KIND_UZ = {"ace": "ACE", "4k": "4K", "3k": "3K", "clutch": "Clutch", "ninja_defuse": "Ninja defuse",
           "montage": "Montaj", "narezka": "Narezka", "round": "Raund"}  # fmt: skip
STATUS_UZ = {
    "queued": "navbatda",
    "recording": "yozilmoqda",
    "encoding": "kodlanmoqda",
    "done": "tayyor",
    "failed": "xato",
}

def make_bot() -> Bot:
    s = get_bot_settings()
    api = TelegramAPIServer.from_base(s.telegram_api_base, is_local=s.is_local_api)
    return Bot(token=s.telegram_bot_token, session=AiohttpSession(api=api))


# --------------------------------------------------------------------------- linking


def link_chat(code: str, chat_id: int, username: str | None) -> str | None:
    """Consume a one-time code; returns the linked SteamID or None."""
    with get_sessionmaker()() as s:
        row = s.get(TelegramLinkCode, code.strip().upper())
        if row is None or row.used_at is not None:
            return None
        exp = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=timezone.utc)
        if exp < utcnow():
            return None
        row.used_at = utcnow()
        link = s.get(TelegramLink, row.steamid) or TelegramLink(steamid=row.steamid, chat_id=chat_id)
        link.chat_id, link.username, link.linked_at = chat_id, username, utcnow()
        s.add(link)
        s.commit()
        return row.steamid


def latest_clips(chat_id: int, limit: int = 5) -> tuple[str | None, list[tuple[Clip, str]]]:
    with get_sessionmaker()() as s:
        link = s.scalars(select(TelegramLink).where(TelegramLink.chat_id == chat_id)).first()
        if link is None:
            return None, []
        clips = s.scalars(
            select(Clip).where(Clip.requested_by == link.steamid, Clip.kind != "segment").order_by(Clip.id.desc()).limit(limit)
        ).all()
        maps = {m.id: m.map for m in s.scalars(select(Match).where(Match.id.in_({c.match_id for c in clips}))).all()}
        return link.steamid, [(c, maps.get(c.match_id) or "") for c in clips]


def clip_title(c: Clip, map_name: str) -> str:
    kind = KIND_UZ.get(c.kind, c.kind)
    if c.kind in ("montage", "narezka"):  # phase 5: may span rounds and matches
        return f"{kind}: {c.detail or c.player_name}"
    if c.kind == "round":  # phase 5: a full round from one player's POV
        return f"{c.player_name} — to'liq raund {c.round}" + (f" ({map_name})" if map_name else "")
    detail = f" {c.detail}" if c.detail and c.detail.lower() != c.kind.lower() else ""
    where = f" · {map_name}" if map_name else ""
    return f"{c.player_name} — {kind}{detail} (Raund {c.round}{where})"


async def cmd_start(message: Message, command: CommandObject) -> None:
    code = (command.args or "").strip()
    if not code:
        await message.answer(
            "Salom! Bu csdemo boti.\n"
            "Hisobingizni ulash uchun saytdagi «Kliplar» sahifasida «Telegram'ni ulash» tugmasini bosing "
            "va berilgan kodni shu yerga yuboring: /start KOD"
        )
        return
    user = message.from_user
    steamid = await asyncio.to_thread(link_chat, code, message.chat.id, user.username if user else None)
    if steamid is None:
        await message.answer("Kod noto'g'ri yoki muddati o'tgan. Saytdan yangi kod oling.")
        return
    await message.answer(f"✅ Ulandi! SteamID: {steamid}\nKliplar tayyor bo'lganda shu yerga yuboriladi. /clips — oxirgi kliplar.")


async def cmd_clips(message: Message) -> None:
    steamid, rows = await asyncio.to_thread(latest_clips, message.chat.id)
    if steamid is None:
        await message.answer("Bu chat hali ulanmagan. Saytdan kod oling va /start KOD yuboring.")
        return
    if not rows:
        await message.answer("Hali kliplar yo'q. Saytda highlight yonidagi «Klip yozish» tugmasini bosing.")
        return
    base = get_bot_settings().csdemo_public_url.rstrip("/")
    lines = ["Oxirgi kliplar:"]
    for c, m in rows:
        line = f"#{c.id} {clip_title(c, m)} — {STATUS_UZ.get(c.status, c.status)}"
        if c.status == "recording" or c.status == "encoding":
            line += f" {int((c.progress or 0) * 100)}%"
        lines.append(line)
    if base:
        lines.append(f"\nHammasi: {base}/clips")
    await message.answer("\n".join(lines))


async def cmd_help(message: Message) -> None:
    await message.answer("/start KOD — hisobni ulash\n/clips — oxirgi kliplar")


def make_dispatcher() -> Dispatcher:
    router = Router(name="csdemo")
    router.message.register(cmd_start, CommandStart())
    router.message.register(cmd_clips, Command("clips"))
    router.message.register(cmd_help, Command("help"))
    dp = Dispatcher()
    dp.include_router(router)
    return dp


# --------------------------------------------------------------------------- notifications


def _load_for_notify(clip_id: int):
    with get_sessionmaker()() as s:
        c = s.get(Clip, clip_id)
        if c is None:
            return None
        link = s.get(TelegramLink, c.requested_by) if c.requested_by else None
        m = s.get(Match, c.match_id)
        return c, (link.chat_id if link else None), (m.map if m else "")


def _mark(clip_id: int, error: str | None) -> None:
    with get_sessionmaker()() as s:
        c = s.get(Clip, clip_id)
        if c is None:
            return
        c.notify_error = error
        if error is None:
            c.notified_at = utcnow()
        s.commit()


async def notify_clip(ctx: dict, clip_id: int) -> str:
    """arq job on the csdemo:bot queue: send the finished clip to the requester's chat."""
    bot: Bot = ctx["bot"]
    loaded = await asyncio.to_thread(_load_for_notify, clip_id)
    if loaded is None:
        return "missing"
    clip, chat_id, map_name = loaded
    if clip.status != "done":
        return "not-done"
    if chat_id is None:
        await asyncio.to_thread(_mark, clip_id, "requester has no linked Telegram chat")
        return "no-chat"
    s = get_bot_settings()
    path = clip_file_path(clip)
    caption = f"🎬 Klip tayyor: {clip_title(clip, map_name)}"
    base = s.csdemo_public_url.rstrip("/")
    if path is None or not path.is_file():
        await bot.send_message(chat_id, caption + "\n(fayl topilmadi)")
        await asyncio.to_thread(_mark, clip_id, "file missing")
        return "file-missing"
    size = path.stat().st_size
    if size > s.upload_limit_bytes:
        link = f"\nYuklab olish: {base}/clips" if base else ""
        await bot.send_message(chat_id, f"{caption}\nFayl Telegram uchun juda katta ({size // (1024 * 1024)} MB).{link}")
        await asyncio.to_thread(_mark, clip_id, None)
        return "too-big"
    await bot.send_video(
        chat_id,
        FSInputFile(path, filename=f"csdemo_clip_{clip.id}.mp4"),
        caption=caption,
        duration=int(clip.duration_s) if clip.duration_s else None,
        width=clip.width,
        height=clip.height,
        supports_streaming=True,
        request_timeout=600,
    )
    await asyncio.to_thread(_mark, clip_id, None)
    log.info("clip %s sent to chat %s", clip_id, chat_id)
    return "sent"
