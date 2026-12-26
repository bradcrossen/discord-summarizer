import json
import os

import pytest

from summarizer.accounts import MAX_CHOICES, MAX_MESSAGE, Accounts, Store, fold


def discord(id, user, shown=None, status="verified", tier="confirmed", why="Main"):
    return {"id": id, "user": user, "shown": shown or user, "status": status,
            "tier": tier, "why": why}


def kick(name, tier="confirmed", why="Said so"):
    return {"name": name, "tier": tier, "why": why}


def person(name, discord=(), kick=(), note=""):
    return {"name": name, "discord": list(discord), "kick": list(kick), "note": note}


PEOPLE = [
    person("Ann", [discord("1", "ann.dc", "Ann ★"),
                   discord("2", "ann_two", status="left", tier="possible", why="Similar phrases")],
           [kick("Ann_K"), kick("OldAnn", "likely", "Same odd line")]),
    person("Bob", [discord("3", "al_bob", status="banned")], [kick("klo_bob", why="Wrote *his* name")]),
    person("Cy", [discord("4", "cy")]),
    person("Dee", [], [kick("deedee")], note="Not found on Discord."),
    person("Pap", [discord("5", "papdc")], [kick("bad_pap"), kick("b_a_d_pap", "same name", "Same name")]),
    person("Joey", [discord("6", "joey_a")]),
    person("Joe", [discord("7", "joey_b", "Joey")]),
]


@pytest.fixture
def accounts():
    return Accounts({"made": "2026-12-25", "people": PEOPLE})


def first(text):
    return text.splitlines()[0]


def test_right_click_lists_every_account_with_how_sure_each_is(accounts):
    text = accounts.for_member("1", "whatever")
    assert first(text) == "**Ann**"
    assert "- [Ann\\_K](<https://kick.com/ann-k>): confirmed. Said so" in text
    assert "likely. Same odd line" in text
    assert "- <@2> `ann_two`: left, possible. Similar phrases" in text
    assert "Main" not in text


def test_right_click_on_an_uncertain_alt_says_so_first(accounts):
    assert first(accounts.for_member("2", "x")) == "`ann_two` is possibly **Ann**"


def test_right_click_with_no_match_and_with_a_stranger(accounts):
    assert "- None found" in accounts.for_member("4", "cy")
    stranger = accounts.for_member("99", "New *Guy*")
    assert stranger.startswith("No Kick account known for **New \\*Guy\\***")
    assert "Dec 25" in stranger


def test_kick_name_finds_someone_who_was_banned(accounts):
    for typed in ("klo_bob", "KLO_BOB", "@klo_bob", "klobob", "https://kick.com/klo-bob?x=1"):
        text = accounts.for_name(typed)
        assert first(text) == "`klo_bob` on Kick is **Bob**"
        assert "<@3> `al_bob`: banned" in text
    assert "Wrote \\*his\\* name" in text


def test_uncertain_kick_match_is_never_stated_as_fact(accounts):
    assert first(accounts.for_name("oldann")) == "`OldAnn` on Kick is likely **Ann**"
    assert first(accounts.for_name("b_a_d_pap")) == "`b_a_d_pap` on Kick has the same name as **Pap**"
    assert first(accounts.for_name("bad_pap")) == "`bad_pap` on Kick is **Pap**"


def test_discord_names_and_kick_only_people_can_be_searched(accounts):
    assert first(accounts.for_name("al_bob")) == "**Bob**"
    assert first(accounts.for_name("Dee")) == "`deedee` on Kick is **Dee**"
    assert "Not found on Discord." in accounts.for_name("Dee")


def test_a_shared_name_lists_everyone_who_uses_it(accounts):
    text = accounts.for_name("joey")
    assert first(text) == "More than one person uses **joey**:"
    assert "**Joey**" in text and "**Joe**" in text


def test_unknown_names_offer_close_ones_or_say_so(accounts):
    text = accounts.for_name("kloo_bob")
    assert "isn't on the list. Close names:" in text and "`klo_bob`" in text
    assert "never been matched" in accounts.for_name("zzzzzz")
    assert "never been matched" in accounts.for_name("★")


def test_suggestions_put_names_that_start_with_it_first(accounts):
    values = [value for _, value in accounts.suggest("ann")]
    assert values[0] == "Ann_K" and "OldAnn" in values
    assert len(accounts.suggest("")) <= MAX_CHOICES
    assert all(len(label) <= 100 for label, _ in accounts.suggest(""))


def test_a_long_answer_is_cut_at_a_whole_line_and_keeps_the_footer():
    big = person("Big", [discord("1", "big")], [kick(f"name{i}", why="x" * 100) for i in range(40)])
    text = Accounts({"made": "2026-12-25", "people": [big]}).for_member("1", "big")
    assert len(text) <= MAX_MESSAGE
    assert text.splitlines()[-2] == "- …" and text.splitlines()[-1].startswith("-# From Dec 25")


def test_names_made_of_symbols_still_have_a_key():
    assert fold("★") == "★" and fold("𝐀nn_") == "ann"


def write(path, people, made="2026-12-25"):
    path.write_text(json.dumps({"made": made, "people": people}), encoding="utf-8")


def test_a_new_file_is_picked_up_and_a_broken_one_is_ignored(tmp_path):
    path = tmp_path / "accounts.json"
    write(path, PEOPLE[:1])
    store = Store(path)
    assert len(store.get().people) == 1
    write(path, PEOPLE)
    assert len(store.get().people) == len(PEOPLE)
    path.write_text("{ half a fi", encoding="utf-8")
    assert len(store.get().people) == len(PEOPLE)
    write(path, PEOPLE[:2])
    os.utime(path, (1, 1))
    assert len(store.get().people) == 2


def test_a_broken_file_with_nothing_to_fall_back_on_is_an_error(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises((ValueError, KeyError, TypeError)):
        Store(path).get()
