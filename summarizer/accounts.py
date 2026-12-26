"""Who is who between the Discord server and Kick, read from ACCOUNTS_PATH.

The file is made by hand elsewhere and is private: it never belongs in this
repo or in the image, only on the /config volume.

    {"made": "2026-01-31",
     "people": [{"name": "Ann", "note": "",
                 "discord": [{"id": "1", "user": "ann", "shown": "Ann",
                              "status": "verified", "tier": "confirmed", "why": ""}],
                 "kick": [{"name": "Ann_K", "tier": "likely", "why": "..."}]}]}

Nothing here talks to Discord; ``lookup`` does that.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Optional

log = logging.getLogger("summarizer.accounts")

# How sure a link is, in the words an answer opens with. An answer has to carry
# this in its first line: someone may act on it without reading the reasons.
TIERS = {"confirmed": "is", "same name": "has the same name as",
         "likely": "is likely", "possible": "is possibly"}
MAX_MESSAGE = 2000
MAX_CHOICES = 25
_WHERE = {"kick": "Kick", "discord": "Discord"}

_KICK_URL = re.compile(r"^(?:https?://)?(?:www\.)?kick\.com/([^/?#\s]+).*$", re.I)
_MARKDOWN = re.compile(r"([\\`*_~|>#\[\]()<@:-])")


def plain(text: str) -> str:
    """A name typed by a stranger, with nothing left in it Discord would format."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


def code(handle: str) -> str:
    return "`" + handle.replace("`", "'") + "`"


def fold(name: str) -> str:
    """What two spellings of one name share. Names made only of symbols keep them."""
    text = unicodedata.normalize("NFKC", name).casefold().strip().lstrip("@")
    return "".join(c for c in text if c.isalnum()) or text


def _handle(hit: tuple[str, dict, dict]) -> str:
    kind, account, _ = hit
    return account["name"] if kind == "kick" else account["user"]


class Accounts:
    def __init__(self, data: dict):
        self.made = date.fromisoformat(data["made"])
        self.people: list[dict] = data["people"]
        self.by_id: dict[str, tuple[dict, dict]] = {}
        # Every searchable name: folded -> [(kind, account, person)], Kick first,
        # so a name one person uses on both sides answers for the Kick account.
        self.names: dict[str, list[tuple[str, dict, dict]]] = {}
        for person in self.people:
            for account in person["kick"]:
                self._add(account["name"], "kick", account, person)
        for person in self.people:
            for account in person["discord"]:
                self.by_id[account["id"]] = (account, person)
                self._add(account["user"], "discord", account, person)
                self._add(account["shown"], "discord", account, person)
            if person["discord"]:
                self._add(person["name"], "discord", person["discord"][0], person)
            elif person["kick"]:
                self._add(person["name"], "kick", person["kick"][0], person)

    def _add(self, name: str, kind: str, account: dict, person: dict) -> None:
        hits = self.names.setdefault(fold(name), [])
        if not any(kind == k and account is a for k, a, _ in hits):
            hits.append((kind, account, person))

    # -- answers -------------------------------------------------------------

    def for_member(self, user_id: str, name: str) -> str:
        """The answer for a right-click on a member."""
        hit = self.by_id.get(str(user_id))
        if hit is None:
            return (f"No Kick account known for **{plain(name)}**. They aren't on the list, "
                    f"made on {self._made()}: it covers members who were Verified by then, "
                    "and anyone else with a match.")
        return self._card("discord", *hit)

    def for_name(self, query: str) -> str:
        """The answer for a typed Kick (or Discord) name."""
        query = query.strip()[:100]
        url = _KICK_URL.match(query)
        typed = url.group(1) if url else query
        wanted = fold(typed)
        hits = self.names.get(wanted, [])
        # b_a_d and bad fold to the same thing, so the exact spelling wins.
        exact = [hit for hit in hits if _handle(hit).casefold() == typed.lstrip("@").casefold()]
        hits = exact or hits
        people = {id(person): person for _, _, person in hits}
        if len(people) == 1:
            return self._card(*hits[0])
        if hits:
            return self._several(f"More than one person uses **{plain(query)}**:", hits)
        close = [hit for name in self._close(wanted) for hit in self.names[name]][:8]
        if close:
            return self._several(f"**{plain(query)}** isn't on the list. Close names:", close)
        return (f"**{plain(query)}** isn't on the list. Most Kick chatters have never been "
                "matched to a Discord account.")

    def suggest(self, typed: str) -> list[tuple[str, str]]:
        """(label, value) pairs for the search box as someone types."""
        wanted = fold(typed)
        found: dict[str, str] = {}
        ranked = sorted((n for n in self.names if wanted in n),
                        key=lambda n: (not n.startswith(wanted),
                                       self.names[n][0][0] != "kick", len(n), n))
        for name in ranked:
            for hit in self.names[name]:
                kind, _, person = hit
                handle = _handle(hit)
                label = f"{handle} ({_WHERE[kind]}, {person['name']})"
                found.setdefault(handle, label[:100])
            if len(found) >= MAX_CHOICES:
                break
        return [(label, handle) for handle, label in found.items()][:MAX_CHOICES]

    # -- wording -------------------------------------------------------------

    def _made(self) -> str:
        return f"{self.made:%b} {self.made.day}"

    def _close(self, wanted: str) -> list[str]:
        if len(wanted) < 3:
            return []
        inside = sorted((n for n in self.names if wanted in n), key=len)[:8]
        return inside or difflib.get_close_matches(wanted, self.names, n=5, cutoff=0.75)

    def _several(self, opening: str, hits: list[tuple[str, dict, dict]]) -> str:
        lines = [opening]
        for hit in hits:
            kind, account, person = hit
            line = (f"- {code(_handle(hit))} on {_WHERE[kind]} {TIERS[account['tier']]} "
                    f"**{plain(person['name'])}**")
            if line not in lines:
                lines.append(line)
        return _fit(lines)

    def _card(self, kind: str, account: dict, person: dict) -> str:
        name = f"**{plain(person['name'])}**"
        if kind == "kick":
            lines = [f"{code(account['name'])} on Kick {TIERS[account['tier']]} {name}"]
        elif account["tier"] == "confirmed":
            lines = [name]
        else:
            lines = [f"{code(account['user'])} {TIERS[account['tier']]} {name}"]

        lines.append("**Kick**")
        for k in person["kick"]:
            # Kick puts a dash in a channel's address where the name has an underscore.
            page = k["name"].lower().replace("_", "-")
            lines.append(f"- [{plain(k['name'])}](<https://kick.com/{page}>): "
                         f"{k['tier']}. {plain(k['why'])}")
        if not person["kick"]:
            lines.append("- None found")
        lines.append("**Discord**")
        for d in person["discord"]:
            sure = "" if d["tier"] == "confirmed" else f", {d['tier']}"
            why = "" if d["why"].startswith("Main") or not d["why"] else f". {plain(d['why'])}"
            lines.append(f"- <@{d['id']}> {code(d['user'])}: {d['status']}{sure}{why}")
        if not person["discord"]:
            lines.append("- None found")
        if person["note"]:
            lines.append(plain(person["note"]))
        lines.append(f"-# From {self._made()}. Possible means a lead, not proof.")
        return _fit(lines)


def _fit(lines: list[str]) -> str:
    """Whole lines only, within Discord's limit; the last line always stays."""
    if len("\n".join(lines)) <= MAX_MESSAGE:
        return "\n".join(lines)
    *body, last = lines
    while len("\n".join([*body, "- …", last])) > MAX_MESSAGE:
        body.pop()
    return "\n".join([*body, "- …", last])


class Store:
    """The file, read again whenever it changes so an update needs no restart."""

    def __init__(self, path: Path):
        self.path = path
        self._stamp: Optional[tuple[int, int]] = None
        self._accounts: Optional[Accounts] = None

    def get(self) -> Accounts:
        stat = self.path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        if stamp != self._stamp:
            try:
                self._accounts = Accounts(json.loads(self.path.read_text(encoding="utf-8")))
                log.info("Read %d people from %s", len(self._accounts.people), self.path)
            except (ValueError, KeyError, TypeError) as exc:
                # A half-copied or mistyped file must not take the lookups down.
                if self._accounts is None:
                    raise
                log.warning("Keeping the previous account list; %s is not usable: %s",
                            self.path, exc)
            self._stamp = stamp
        assert self._accounts is not None
        return self._accounts
