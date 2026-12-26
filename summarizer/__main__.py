"""python -m summarizer            run the daily schedule (the container's CMD)
python -m summarizer --once     digest the last 24 hours now
python -m summarizer --hours 6  digest the last 6 hours now
python -m summarizer --redo     digest the last scheduled window again now
        --channel ID            only this one of the configured channels
        --dry-run               print the webhook payload instead of posting it
        --show-transcript       also print what Claude is given
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import config, job, presence, scheduler


def main() -> int:
    parser = argparse.ArgumentParser(prog="summarizer", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--hours", type=float)
    parser.add_argument("--redo", action="store_true")
    parser.add_argument("--channel", metavar="ID")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--show-transcript", action="store_true")
    args = parser.parse_args()
    if args.redo and args.hours is not None:
        parser.error("--redo covers the last scheduled window; it takes no --hours")
    if args.channel and not (args.once or args.redo or args.dry_run
                             or args.hours is not None):
        parser.error("--channel goes with --once, --hours, --redo or --dry-run")
    if args.channel and args.channel not in config.channel_ids():
        parser.error("--channel must be one of the ids in DISCORD_CHANNEL_ID")

    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    # httpx logs every request URL at INFO, and a webhook URL is its own
    # credential. Keep it out of `docker logs`.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    manual = args.once or args.hours is not None or args.dry_run or args.redo
    unset = config.missing(dry_run=args.dry_run)
    if unset:
        logging.error("Not configured: set %s. See the README.", ", ".join(unset))
        return 2

    log = logging.getLogger("summarizer")
    log.info("discord-summarizer commit=%s model=%s schedule=%s %s",
             config.GIT_SHA, config.SUMMARY_MODEL, config.SUMMARY_TIME, config.SUMMARY_TZ)

    if manual:
        # A manual run never touches the schedule's state, so trying the bot out
        # at 7PM cannot suppress the real digest at 8.
        start, end = manual_window(datetime.now(timezone.utc), args.hours, args.redo)
        asyncio.run(job.run(start, end, dry_run=args.dry_run,
                            show_transcript=args.show_transcript,
                            channel_ids=[args.channel] if args.channel else None))
        return 0

    # `docker stop` sends SIGTERM, which PID 1 ignores unless it has a handler:
    # without this every stop waits out the 10s grace period and is then killed.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        asyncio.run(run_scheduled())
    except KeyboardInterrupt:
        pass
    return 0


async def run_scheduled() -> None:
    # Here rather than at the top: only the schedule needs discord.py, so a manual
    # digest on a dev box runs without it.
    from . import lookup

    # The online-count sampler and the account lookups ride along with the daily
    # digest. None of them lets an exception out, so one cannot stop another.
    await asyncio.gather(scheduler.run_forever(job.run), presence.run_forever(),
                         lookup.run_forever())


def manual_window(now: datetime, hours: Optional[float],
                  redo: bool) -> tuple[datetime, datetime]:
    if redo:
        # Exactly the window the last scheduled run covered, however long after
        # it this is run - for re-posting a digest that went wrong.
        return scheduler.window_for(scheduler.previous_run(now))
    # UTC, so "24 hours" is elapsed time even across a DST change.
    return now - timedelta(hours=hours if hours is not None else 24), now


if __name__ == "__main__":
    sys.exit(main())
