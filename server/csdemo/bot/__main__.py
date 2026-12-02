"""python -m csdemo.bot — Telegram long polling + arq worker for the csdemo:bot queue."""

from __future__ import annotations

import asyncio
import logging
import sys

from arq import func
from arq.worker import Worker

from csdemo import queue
from csdemo.api.db import init_db

from .config import get_bot_settings
from .core import make_bot, make_dispatcher, notify_clip


async def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_bot_settings()
    if not s.telegram_bot_token:
        # Idle instead of exiting so `restart: unless-stopped` does not spin.
        logging.error("TELEGRAM_BOT_TOKEN is not set; the bot is idle (clips are not sent to Telegram)")
        await asyncio.Event().wait()
    if not queue.enabled():
        logging.error("CSDEMO_REDIS_URL is not set")
        return 2
    await asyncio.to_thread(init_db)
    bot = make_bot()
    dp = make_dispatcher()
    worker = Worker(
        functions=[func(notify_clip, name=queue.JOB_NOTIFY, max_tries=5, timeout=900)],
        queue_name=queue.BOT_QUEUE,
        redis_settings=queue.redis_settings(),
        ctx={"bot": bot},
        handle_signals=False,
        max_jobs=2,
    )
    wtask = asyncio.create_task(worker.async_run(), name="arq-bot-worker")
    try:
        # Polling owns SIGINT/SIGTERM; when it stops, the queue worker stops too.
        await dp.start_polling(bot, handle_signals=True, close_bot_session=False)
    finally:
        wtask.cancel()
        await asyncio.gather(wtask, return_exceptions=True)
        await worker.close()
        await bot.session.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
