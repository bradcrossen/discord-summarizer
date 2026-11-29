"""Sample the server's online count, for graphing later.

Every PRESENCE_INTERVAL_MINUTES one row goes onto PRESENCE_PATH:

    time,online,members
    2026-11-21T20:10:00+00:00,143,2210

Time is UTC. Nothing here feeds the digest; the file only grows. Discord keeps
no history of these counts, so whatever is not sampled is gone.
"""

from __future__ import annotations

import csv
import logging
import math
from datetime import datetime, timezone
from typing import Optional

import httpx

from . import config, discord_api, scheduler

log = logging.getLogger("summarizer.presence")

HEADER = ["time", "online", "members"]


def next_sample(now: datetime, minutes: float) -> datetime:
    """The next multiple of ``minutes`` past the hour (in UTC epoch terms), so
    readings land on :00, :10, :20 and stay comparable across restarts."""
    step = minutes * 60
    epoch = now.astimezone(timezone.utc).timestamp()
    return datetime.fromtimestamp((math.floor(epoch / step) + 1) * step, tz=timezone.utc)


def append(at: datetime, online: Optional[int], members: Optional[int]) -> None:
    path = config.PRESENCE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(HEADER)
        writer.writerow([at.astimezone(timezone.utc).isoformat(timespec="seconds"),
                         "" if online is None else online,
                         "" if members is None else members])


async def sample(at: datetime, client: httpx.AsyncClient,
                 guild_id: Optional[str]) -> Optional[str]:
    """Take one reading and return the guild id, looked up once and reused."""
    if guild_id is None:
        channel = await discord_api.fetch_channel(config.channel_ids()[0], client)
        guild_id = channel.get("guild_id")
        if not guild_id:
            raise discord_api.DiscordError("the channel is not in a server")
    counts = await discord_api.fetch_guild_counts(guild_id, client)
    append(at, counts["online"], counts["members"])
    return guild_id


async def run_forever() -> None:
    minutes = config.PRESENCE_INTERVAL_MINUTES
    if minutes <= 0:
        log.info("Online-count sampling is off (PRESENCE_INTERVAL_MINUTES=0)")
        return
    log.info("Sampling the online count every %g minutes into %s",
             minutes, config.PRESENCE_PATH)
    guild_id: Optional[str] = None
    failing = False
    async with discord_api.new_client() as client:
        while True:
            at = next_sample(datetime.now(timezone.utc), minutes)
            await scheduler._sleep_until(at)
            try:
                guild_id = await sample(at, client, guild_id)
                if failing:
                    log.info("Online-count sampling recovered")
                failing = False
            except Exception as exc:
                # Logged, never posted: a Discord hiccup every ten minutes would
                # flood the channel. Logged once per outage, not per miss.
                if not failing:
                    log.warning("Online-count sample failed, will keep trying: %s", exc)
                failing = True
