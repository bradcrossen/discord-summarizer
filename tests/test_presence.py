import asyncio
import csv
from datetime import datetime, timezone

import httpx
import pytest

from summarizer import config, discord_api, presence


@pytest.fixture(autouse=True)
def settings(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DISCORD_BOT_TOKEN", "bot-token")
    monkeypatch.setattr(config, "DISCORD_CHANNEL_ID", "555")
    monkeypatch.setattr(config, "DISCORD_API_BASE", "https://discord.test/api")
    monkeypatch.setattr(config, "PRESENCE_PATH", tmp_path / "presence.csv")


def rows():
    with config.PRESENCE_PATH.open(encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def test_samples_land_on_interval_boundaries():
    now = datetime(2026, 11, 21, 20, 13, 42, tzinfo=timezone.utc)
    assert presence.next_sample(now, 10) == datetime(2026, 11, 21, 20, 20, tzinfo=timezone.utc)
    on_edge = datetime(2026, 11, 21, 20, 20, tzinfo=timezone.utc)
    assert presence.next_sample(on_edge, 10) == datetime(2026, 11, 21, 20, 30, tzinfo=timezone.utc)


def test_sample_looks_up_the_server_once_and_appends_rows():
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bot bot-token"
        paths.append(request.url.path)
        if request.url.path.endswith("/channels/555"):
            return httpx.Response(200, json={"id": "555", "guild_id": "777"})
        assert request.url.params["with_counts"] == "true"
        return httpx.Response(200, json={"id": "777", "approximate_presence_count": 143,
                                         "approximate_member_count": 2210})

    first = datetime(2026, 11, 21, 20, 10, tzinfo=timezone.utc)
    second = datetime(2026, 11, 21, 20, 20, tzinfo=timezone.utc)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            guild = await presence.sample(first, client, None)
            await presence.sample(second, client, guild)

    asyncio.run(go())

    assert paths == ["/api/channels/555", "/api/guilds/777", "/api/guilds/777"]
    assert rows() == [
        ["time", "online", "members"],
        ["2026-11-21T20:10:00+00:00", "143", "2210"],
        ["2026-11-21T20:20:00+00:00", "143", "2210"],
    ]


def test_a_missing_count_is_left_blank():
    presence.append(datetime(2026, 11, 21, 20, 10, tzinfo=timezone.utc), None, 2210)
    assert rows()[1] == ["2026-11-21T20:10:00+00:00", "", "2210"]


def test_a_failed_sample_writes_nothing():
    def handler(request):
        return httpx.Response(403, json={"message": "Missing Access"})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await presence.sample(datetime.now(timezone.utc), client, "777")

    with pytest.raises(discord_api.DiscordError):
        asyncio.run(go())
    assert not config.PRESENCE_PATH.exists()


def test_zero_interval_turns_it_off(monkeypatch):
    monkeypatch.setattr(config, "PRESENCE_INTERVAL_MINUTES", 0)
    asyncio.run(presence.run_forever())
    assert not config.PRESENCE_PATH.exists()
