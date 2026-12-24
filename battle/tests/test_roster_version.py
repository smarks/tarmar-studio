"""A stale setup page cannot change the wrong roster line (issue #349).

The setup page names a roster line by its position. Two tabs on one draft,
or a page left open, used to remove or change whichever line had moved into
that position. Every write naming a line now carries the roster version its
page was drawn at; a line added or removed since moves the version, and the
stale write is refused with a sentence saying the roster changed.
"""

import json
from html.parser import HTMLParser

from django.urls import reverse
from django.utils.html import escape

from battle import control
from battle.models import BattleDraft
from battle.refusal_words import refusal_words
from battle.refusals import RosterChanged
from battle.services import (
    add_draft_entry,
    add_draft_team,
    import_party_into_draft,
    remove_draft_entry,
    remove_draft_team,
    set_draft_entry_player,
    set_entry_team,
)
from battle.views import ROSTER_CHANGED_STATUS, ROSTER_VERSION_FIELD
from common.test_helpers import BaseTestCase, create_character
from parties.models import Party, PartyMembership

ARCHER = {"kind": "fighter", "archetype": "archer"}
WIZARD = {"kind": "fighter", "archetype": "wizard"}
BRAWLER = {"kind": "fighter", "archetype": "brawler"}


#: A version no fresh draft is at, so a field that drew a constant, or the
#: wrong value, is told apart from one that drew the draft's.
DRAWN_AT = 3


class MusterLines(HTMLParser):
    """Each roster line's roster versions, as the setup page draws them.

    ``lines`` holds one dict per ``li.muster-entry``: the version each form's
    hidden field carries, by the form's action, and under ``AUTOSAVE`` the
    version the "Played by" menu's autosave posts (``data-entry-version``).
    """

    AUTOSAVE = "autosave"

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[dict[str, list[str]]] = []
        self._depth = 0
        self._action = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        named = dict(attrs)
        classes = (named.get("class") or "").split()
        if tag == "li":
            if self._depth:
                self._depth += 1
            elif "muster-entry" in classes:
                self._depth = 1
                self.lines.append({})
            return
        if not self._depth:
            return
        if tag == "form":
            self._action = named.get("action") or ""
        elif tag == "input" and named.get("name") == ROSTER_VERSION_FIELD:
            self.lines[-1].setdefault(self._action, []).append(named["value"] or "")
        if "data-entry-version" in named:
            self.lines[-1].setdefault(self.AUTOSAVE, []).append(
                named["data-entry-version"] or ""
            )

    def handle_endtag(self, tag: str) -> None:
        if tag == "li" and self._depth:
            self._depth -= 1


def archetypes(draft: BattleDraft) -> list[str]:
    """The stored roster's archetypes, in order."""
    return [
        entry["archetype"] for entry in BattleDraft.objects.get(pk=draft.pk).roster_json
    ]


class RosterVersionServiceTest(BaseTestCase):
    """Two writers interleaving on one draft, each holding its own copy."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.draft = BattleDraft.objects.create(
            created_by=self.dm,
            name="Two tabs",
            roster_json=[ARCHER, WIZARD, BRAWLER],
            teams_json=["Red"],
        )
        # Tab A's copy, drawn before tab B's change.
        self.tab_a = BattleDraft.objects.get(pk=self.draft.pk)
        self.drawn_at = self.tab_a.roster_version

    def line_writes(self, draft: BattleDraft, version: int):
        """Each write that names a line by position, at ``version``."""
        return {
            "remove": lambda: remove_draft_entry(draft, 1, roster_version=version),
            "team": lambda: set_entry_team(draft, 1, "Red", roster_version=version),
            "player": lambda: set_draft_entry_player(
                draft, 1, control.PLAYS_RUNNER, roster_version=version
            ),
        }

    def test_adding_and_removing_moves_the_version(self):
        tab_b = BattleDraft.objects.get(pk=self.draft.pk)
        add_draft_entry(tab_b, self.dm, kind="open_seat")
        self.assertEqual(tab_b.roster_version, self.drawn_at + 1)
        remove_draft_entry(tab_b, 3, roster_version=tab_b.roster_version)
        self.assertEqual(tab_b.roster_version, self.drawn_at + 2)

    def test_a_party_import_moves_the_version(self):
        member = create_character(self.dm, name="Aldwin")
        party = Party.objects.create(owner=self.dm, name="Company")
        PartyMembership.objects.create(party=party, character=member, added_by=self.dm)
        import_party_into_draft(self.draft, self.dm, party.pk)
        self.assertEqual(self.draft.roster_version, self.drawn_at + 1)

    def test_a_team_or_player_change_moves_no_line_and_keeps_the_version(self):
        set_entry_team(self.draft, 0, "Red", roster_version=self.drawn_at)
        set_draft_entry_player(
            self.draft, 0, control.PLAYS_RUNNER, roster_version=self.drawn_at
        )
        add_draft_team(self.draft, "Blue")
        remove_draft_team(self.draft, "Blue")
        self.assertEqual(
            BattleDraft.objects.get(pk=self.draft.pk).roster_version, self.drawn_at
        )

    def test_a_write_from_before_a_removal_elsewhere_is_refused(self):
        """Tab B removes line 0; tab A, still showing it, writes to line 1,
        which is now the brawler, not the wizard it saw."""
        tab_b = BattleDraft.objects.get(pk=self.draft.pk)
        remove_draft_entry(tab_b, 0, roster_version=self.drawn_at)
        for label, write in self.line_writes(self.tab_a, self.drawn_at).items():
            with self.subTest(label):
                with self.assertRaisesMessage(
                    RosterChanged, refusal_words().services.roster_changed
                ):
                    write()
                stored = BattleDraft.objects.get(pk=self.draft.pk)
                self.assertEqual(archetypes(self.draft), ["wizard", "brawler"])
                self.assertNotIn("team", stored.roster_json[1])
                self.assertNotIn(control.PLAYS_KEY, stored.roster_json[1])

    def test_a_write_from_before_an_add_elsewhere_is_refused(self):
        tab_b = BattleDraft.objects.get(pk=self.draft.pk)
        add_draft_entry(tab_b, self.dm, kind="fighter", archetype="archer")
        for label, write in self.line_writes(self.tab_a, self.drawn_at).items():
            with self.subTest(label), self.assertRaises(RosterChanged):
                write()
        self.assertEqual(
            archetypes(self.draft), ["archer", "wizard", "brawler", "archer"]
        )

    def test_two_tabs_removing_the_same_line_remove_one(self):
        """Both tabs press Remove on the wizard: the first strikes it, the
        second is refused rather than striking the brawler that slid up."""
        tab_b = BattleDraft.objects.get(pk=self.draft.pk)
        remove_draft_entry(tab_b, 1, roster_version=self.drawn_at)
        with self.assertRaises(RosterChanged):
            remove_draft_entry(self.tab_a, 1, roster_version=self.drawn_at)
        self.assertEqual(archetypes(self.draft), ["archer", "brawler"])

    def test_the_version_is_read_off_the_locked_row(self):
        """Tab A's in-memory copy still says the old version; a page drawn
        after the change, naming the new one, is let through."""
        tab_b = BattleDraft.objects.get(pk=self.draft.pk)
        remove_draft_entry(tab_b, 0, roster_version=self.drawn_at)
        stale_copy = self.tab_a
        for label, write in self.line_writes(stale_copy, tab_b.roster_version).items():
            if label == "remove":
                continue
            with self.subTest(label):
                write()
        remove_draft_entry(stale_copy, 1, roster_version=tab_b.roster_version)
        self.assertEqual(archetypes(self.draft), ["wizard"])


class RosterVersionViewTest(BaseTestCase):
    """The setup page carries the version, and a stale post is a conflict."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.login_as(self.dm)
        self.draft = BattleDraft.objects.create(
            created_by=self.dm,
            name="Two tabs",
            roster_json=[ARCHER, WIZARD, BRAWLER],
            teams_json=["Red"],
        )
        BattleDraft.objects.filter(pk=self.draft.pk).update(roster_version=DRAWN_AT)
        self.draft.refresh_from_db()
        self.setup_url = reverse("battle:setup", args=[self.draft.pk])

    def drawn_version(self) -> str:
        """The roster version the setup page, drawn now, posts with.

        Every line must carry the draft's version on each of its three forms
        (remove, team, player) and on its "Played by" autosave.
        """
        stored = str(BattleDraft.objects.get(pk=self.draft.pk).roster_version)
        parser = MusterLines()
        parser.feed(self.client.get(self.setup_url).content.decode())
        roster = BattleDraft.objects.get(pk=self.draft.pk).roster_json
        self.assertEqual(len(parser.lines), len(roster))
        writes = [
            reverse(name, args=[self.draft.pk])
            for name in (
                "battle:setup-remove",
                "battle:setup-entry-team",
                "battle:setup-entry-player",
            )
        ]
        for number, line in enumerate(parser.lines):
            for write in (*writes, MusterLines.AUTOSAVE):
                with self.subTest(line=number, write=write):
                    self.assertEqual(line.get(write), [stored])
        return stored

    def post(self, name: str, body: dict):
        return self.client.post(reverse(name, args=[self.draft.pk]), body)

    def line_posts(self, version: str) -> dict[str, tuple[str, dict]]:
        """Each form that names a line, posting line 1 at ``version``."""
        line = {"index": "1", ROSTER_VERSION_FIELD: version}
        return {
            "remove": ("battle:setup-remove", line),
            "team": ("battle:setup-entry-team", {**line, "team": "Red"}),
            "player": (
                "battle:setup-entry-player",
                {**line, control.PLAYS_KEY: control.PLAYS_RUNNER},
            ),
        }

    def autosave(self, version):
        body = {"field": control.PLAYS_KEY, "index": 1, "value": control.PLAYS_RUNNER}
        if version is not None:
            body[ROSTER_VERSION_FIELD] = version
        return self.client.post(
            reverse("battle:setup-update", args=[self.draft.pk]),
            json.dumps(body),
            content_type="application/json",
        )

    def test_the_page_draws_its_version_on_every_line_write(self):
        self.assertEqual(self.drawn_version(), str(DRAWN_AT))
        name, body = self.line_posts(str(DRAWN_AT))["remove"]
        self.assertRedirects(self.post(name, body), self.setup_url)
        self.assertEqual(self.drawn_version(), str(DRAWN_AT + 1))

    def test_a_post_from_the_page_as_drawn_goes_through(self):
        version = self.drawn_version()
        for label, (name, body) in self.line_posts(version).items():
            if label == "remove":
                continue
            with self.subTest(label):
                self.assertRedirects(self.post(name, body), self.setup_url)
        name, body = self.line_posts(version)["remove"]
        self.assertRedirects(self.post(name, body), self.setup_url)
        self.assertEqual(archetypes(self.draft), ["archer", "brawler"])

    def test_a_second_tab_s_stale_post_is_refused_and_redrawn(self):
        """Tab A and tab B draw the page; B removes the archer; A's post
        naming line 1 (the wizard it sees, now the brawler) is refused, and
        the page it gets back shows the roster as it stands."""
        tab_a_version = self.drawn_version()
        name, body = self.line_posts(self.drawn_version())["remove"]
        self.assertRedirects(self.post(name, {**body, "index": "0"}), self.setup_url)
        for label, (name, body) in self.line_posts(tab_a_version).items():
            with self.subTest(label):
                response = self.post(name, body)
                self.assertContains(
                    response,
                    escape(refusal_words().services.roster_changed),
                    status_code=ROSTER_CHANGED_STATUS,
                )
                self.assertContains(
                    response,
                    f'name="{ROSTER_VERSION_FIELD}" value="{tab_a_version}"',
                    count=0,
                    status_code=ROSTER_CHANGED_STATUS,
                )
        stored = BattleDraft.objects.get(pk=self.draft.pk)
        self.assertEqual(archetypes(self.draft), ["wizard", "brawler"])
        self.assertNotIn("team", stored.roster_json[1])
        self.assertNotIn(control.PLAYS_KEY, stored.roster_json[1])

    def test_a_post_with_no_version_or_a_garbled_one_is_refused(self):
        for sent in ("", "first", "-1", "²", "9" * 30):
            for label, (name, body) in self.line_posts(sent).items():
                with self.subTest(label, sent=sent[:8]):
                    self.assertEqual(
                        self.post(name, body).status_code, ROSTER_CHANGED_STATUS
                    )
            with self.subTest("remove, no field", sent=sent[:8]):
                name, body = self.line_posts(sent)["remove"]
                body = {
                    key: value
                    for key, value in body.items()
                    if key != ROSTER_VERSION_FIELD
                }
                self.assertEqual(
                    self.post(name, body).status_code, ROSTER_CHANGED_STATUS
                )
        self.assertEqual(archetypes(self.draft), ["archer", "wizard", "brawler"])

    def test_the_autosave_refuses_a_stale_page_and_says_to_reload(self):
        drawn = self.draft.roster_version
        name, body = self.line_posts(str(drawn))["remove"]
        self.post(name, {**body, "index": "0"})
        for version in (drawn, str(drawn), None, True, [drawn + 1]):
            with self.subTest(version=version):
                response = self.autosave(version)
                self.assertEqual(response.status_code, ROSTER_CHANGED_STATUS)
                self.assertEqual(
                    response.json()["error"],
                    refusal_words().services.roster_changed_reload,
                )
        self.assertNotIn(
            control.PLAYS_KEY, BattleDraft.objects.get(pk=self.draft.pk).roster_json[1]
        )
        current = BattleDraft.objects.get(pk=self.draft.pk).roster_version
        self.assertEqual(self.autosave(current).status_code, 200)
