"""Admin-only account lookups in Discord.

Right-click a member -> Apps -> "Kick account" says who they are on Kick, and so
does /discord-lookup, for phones, where there is no right-click. /kick-lookup
finds the Discord member behind a Kick name. All of them answer from
``accounts``, and only the person who asked can see the answer.

This is the one part of the bot that holds a gateway connection: Discord only
delivers commands over that or to a public web address, and the container has no
port open. It asks only for the server's own details (the "guilds" intent), so no
messages or member lists come through, and it stays invisible, so the bot does
not start showing as online.
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from . import accounts, config, discord_api

log = logging.getLogger("summarizer.lookup")

RETRY_SECONDS = 300
FAILED = "The account list can't be read right now. The bot's log says why."

# Discord hides the commands from anyone without this permission and refuses them
# if they try. Not moderators: the list covers their own alts, and some of its
# links are only leads. Server Settings -> Integrations can let others in.
ADMINS = discord.Permissions(administrator=True)


async def _reply(interaction: discord.Interaction, answer) -> None:
    try:
        text = answer()
    except Exception:
        log.exception("An account lookup failed")
        text = FAILED
    await interaction.response.send_message(
        text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


def add_commands(tree: app_commands.CommandTree, store: accounts.Store,
                 guild: discord.abc.Snowflake) -> None:
    @tree.context_menu(name="Kick account", guild=guild)
    @app_commands.default_permissions(ADMINS)
    async def kick_account(interaction: discord.Interaction, user: discord.User) -> None:
        await _reply(interaction, lambda: store.get().for_member(str(user.id), user.display_name))

    @tree.command(name="discord-lookup", description="Find a member's Kick accounts",
                  guild=guild)
    @app_commands.describe(member="Who to look up")
    @app_commands.default_permissions(ADMINS)
    async def discord_lookup(interaction: discord.Interaction, member: discord.User) -> None:
        await _reply(interaction,
                     lambda: store.get().for_member(str(member.id), member.display_name))

    # Not /kick: that is Discord's own command for removing a member.
    @tree.command(name="kick-lookup", description="Find who a Kick account is on Discord",
                  guild=guild)
    @app_commands.describe(name="A Kick name. A Discord name works too, for people who left")
    @app_commands.default_permissions(ADMINS)
    async def kick_lookup(interaction: discord.Interaction, name: str) -> None:
        await _reply(interaction, lambda: store.get().for_name(name))

    @kick_lookup.autocomplete("name")
    async def names(_: discord.Interaction, typed: str) -> list[app_commands.Choice[str]]:
        return [app_commands.Choice(name=label, value=value)
                for label, value in store.get().suggest(typed)]


class Client(discord.Client):
    def __init__(self, store: accounts.Store, guild_id: str):
        super().__init__(intents=discord.Intents(guilds=True), status=discord.Status.invisible)
        self.guild = discord.Object(int(guild_id))
        self.tree = app_commands.CommandTree(self)
        add_commands(self.tree, store, self.guild)

    async def setup_hook(self) -> None:
        # One server only, so the commands never appear anywhere else.
        await self.tree.sync(guild=self.guild)
        log.info("Account lookups are on")


async def _connect(store: accounts.Store) -> None:
    async with discord_api.new_client() as http:
        channel = await discord_api.fetch_channel(config.channel_ids()[0], http)
    if not channel.get("guild_id"):
        raise discord_api.DiscordError("the channel is not in a server")
    async with Client(store, channel["guild_id"]) as client:
        await client.start(config.DISCORD_BOT_TOKEN)


async def run_forever() -> None:
    if not config.ACCOUNTS_PATH.exists():
        log.info("Account lookups are off (no %s)", config.ACCOUNTS_PATH)
        return
    # The library warns at startup about voice extras this bot has no use for.
    discord.VoiceClient.warn_nacl = discord.VoiceClient.warn_dave = False
    store = accounts.Store(config.ACCOUNTS_PATH)
    while True:
        try:
            store.get()
            # Drops and reconnects are handled inside; this returns or raises
            # only when the library gives up.
            await _connect(store)
            log.warning("Account lookups disconnected; trying again in %d s", RETRY_SECONDS)
        except Exception as exc:
            # Logged, never posted, and never let out: the digest runs beside this.
            log.warning("Account lookups stopped, trying again in %d s: %s",
                        RETRY_SECONDS, exc)
        await asyncio.sleep(RETRY_SECONDS)
