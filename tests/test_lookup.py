"""The Discord side: what gets registered, and a command's whole trip.

The trip starts from the JSON Discord sends for an interaction and ends at the
JSON the bot answers with; only the network call in the middle is replaced.
"""

import asyncio
import json

import discord
import pytest
from discord.webhook import async_ as webhook

from summarizer import accounts, config, lookup

from .test_accounts import PEOPLE

GUILD = "777"
USER = {"id": "50", "username": "mod", "discriminator": "0", "global_name": "Mod", "avatar": None}


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "kick_accounts.json"
    path.write_text(json.dumps({"made": "2026-12-25", "people": PEOPLE}), encoding="utf-8")
    return accounts.Store(path)


def member(user):
    return {"user": user, "roles": [], "joined_at": "2026-01-01T00:00:00+00:00", "deaf": False,
            "mute": False, "flags": 0, "permissions": str(1 << 3)}


def interaction(kind, data):
    return {"id": "900", "application_id": "800", "type": kind, "token": "tok", "version": 1,
            "guild_id": GUILD, "channel_id": "600", "member": member(USER), "locale": "en-US",
            "channel": {"id": "600", "type": 0, "name": "general", "position": 0,
                        "permission_overwrites": [], "parent_id": None, "nsfw": False},
            "entitlements": [], "authorizing_integration_owners": {"0": GUILD}, "context": 0,
            "attachment_size_limit": 10485760, "data": {"id": "1000", "guild_id": GUILD, **data}}


def ask(store, monkeypatch, kind, data):
    sent = []

    async def respond(self, interaction_id, token, *, session, params, **_):
        sent.append(params.payload if params.payload is not None else params.multipart)
        return {"interaction": {"id": str(interaction_id), "type": kind}}

    monkeypatch.setattr(webhook.AsyncWebhookAdapter, "create_interaction_response", respond)

    async def go():
        client = lookup.Client(store, GUILD)
        async with client:
            # What logging in would have filled in.
            client._connection.user = discord.ClientUser(
                state=client._connection, data={**USER, "id": "800", "username": "bot"})
            client._connection.parse_interaction_create(interaction(kind, data))
            for _ in range(50):
                if sent:
                    break
                await asyncio.sleep(0.01)

    asyncio.run(go())
    assert len(sent) == 1, "the command did not answer"
    return sent[0]


def target(user_id):
    user = {**USER, "id": user_id, "username": "target", "global_name": "Target"}
    partial = {k: v for k, v in member(user).items() if k not in ("user", "deaf", "mute")}
    return {"users": {user_id: user}, "members": {user_id: partial}}


def right_click(store, monkeypatch, user_id):
    return ask(store, monkeypatch, 2, {
        "name": "Kick account", "type": 2, "target_id": user_id, "resolved": target(user_id)})


def test_only_admin_commands_are_registered_and_only_in_this_server(store):
    async def go():
        async with lookup.Client(store, GUILD) as client:
            assert client.tree.get_commands() == []
            commands = client.tree._get_all_commands(guild=client.guild)
            return [c.to_dict(client.tree) for c in commands], client.intents, client.status

    commands, intents, status = asyncio.run(go())
    assert {(c["name"], c["type"]) for c in commands} == {
        ("Kick account", 2), ("discord-lookup", 1), ("kick-lookup", 1)}
    assert all(int(c["default_member_permissions"]) == 1 << 3 for c in commands)
    assert [name for name, on in intents if on] == ["guilds"] and status is discord.Status.invisible


def test_right_click_answers_privately_and_pings_nobody(store, monkeypatch):
    sent = right_click(store, monkeypatch, "1")
    assert sent["type"] == 4
    assert sent["data"]["flags"] == 64
    assert sent["data"]["allowed_mentions"] == {"parse": []}
    assert sent["data"]["content"].startswith("**Ann**")


def test_right_click_on_someone_not_listed(store, monkeypatch):
    assert "**Target**" in right_click(store, monkeypatch, "12345")["data"]["content"]


@pytest.mark.parametrize("user_id", ["1", "2", "12345"])
def test_picking_a_member_answers_the_same_as_a_right_click(store, monkeypatch, user_id):
    picked = ask(store, monkeypatch, 2, {
        "name": "discord-lookup", "type": 1, "resolved": target(user_id),
        "options": [{"name": "member", "type": 6, "value": user_id}]})
    assert picked == right_click(store, monkeypatch, user_id)


def slash(store, monkeypatch, kind, text, **extra):
    return ask(store, monkeypatch, kind, {
        "name": "kick-lookup", "type": 1,
        "options": [{"name": "name", "type": 3, "value": text, **extra}]})


def test_slash_command_goes_from_kick_to_discord(store, monkeypatch):
    sent = slash(store, monkeypatch, 2, "klo_bob")
    assert sent["data"]["flags"] == 64
    assert sent["data"]["content"].startswith("`klo_bob` on Kick is **Bob**")


def test_typing_offers_names(store, monkeypatch):
    sent = slash(store, monkeypatch, 4, "klo", focused=True)
    assert sent["type"] == 8
    assert sent["data"]["choices"] == [{"name": "klo_bob (Kick, Bob)", "value": "klo_bob"}]


def test_a_missing_file_still_gets_an_answer(store, monkeypatch):
    store.path.unlink()
    sent = right_click(store, monkeypatch, "1")
    assert sent["data"]["content"] == lookup.FAILED and sent["data"]["flags"] == 64


def test_no_file_means_no_connection(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ACCOUNTS_PATH", tmp_path / "none.json")

    async def never(_):
        raise AssertionError("connected")

    monkeypatch.setattr(lookup, "_connect", never)
    asyncio.run(asyncio.wait_for(lookup.run_forever(), 5))


def test_a_failure_is_retried_and_never_reaches_the_digest(store, monkeypatch):
    monkeypatch.setattr(config, "ACCOUNTS_PATH", store.path)
    monkeypatch.setattr(lookup, "RETRY_SECONDS", 0)
    tries = []

    async def fails(_):
        tries.append(1)
        if len(tries) == 3:
            raise asyncio.CancelledError
        raise discord.LoginFailure("bad token")

    monkeypatch.setattr(lookup, "_connect", fails)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(lookup.run_forever())
    assert len(tries) == 3
