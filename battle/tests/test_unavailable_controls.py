"""A greyed control says why, in words the page shows (tarmar-studio #405).

A reason kept in a tooltip is out of reach on a phone and is read by no
screen reader once the control is disabled. Each control below is greyed
for a reason the page knows, and each now has that reason in a visible line
beside it, tied to it by ``aria-describedby``, as "Take this action" was in
#401.
"""

from html.parser import HTMLParser

from django.urls import reverse

from battle.limits import GUEST_LIVE_BATTLE_CAP
from battle.models import Battle, BattleDraft
from battle.refusal_words import refusal_words
from battle.services import MAX_COMBATANTS, add_draft_entry, create_battle
from battle.views import ROSTER_FULL_ID
from battle.wording import words
from common.test_helpers import BaseTestCase, create_character
from parties.models import Party, PartyMembership

from .test_guest_play import GuestClientMixin

#: Where :class:`Elements` notes the form an element sits in, by its action.
IN_FORM = "in-form"


#: Elements that never have an end tag, so are never open around text.
VOID_ELEMENTS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)


class Elements(HTMLParser):
    """Every element's attributes, and the text of each element with an id.

    Each element's attributes also carry, under :data:`IN_FORM`, the action of
    the form it sits in, if any.
    """

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.text: dict[str, str] = {}
        self._open: list[str] = []
        self._form = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "form":
            self._form = attributes.get("action") or ""
        self.tags.append((tag, attributes | {IN_FORM: self._form}))
        if tag in VOID_ELEMENTS:
            return
        element_id = attributes.get("id") or ""
        if element_id:
            self.text.setdefault(element_id, "")
        self._open.append(element_id)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._form = ""
        if tag not in VOID_ELEMENTS and self._open:
            self._open.pop()

    def handle_data(self, data: str) -> None:
        for element_id in filter(None, self._open):
            self.text[element_id] += data

    def with_class(self, name: str) -> list[dict[str, str | None]]:
        return [
            attributes
            for _tag, attributes in self.tags
            if name in (attributes.get("class") or "").split()
        ]

    def holds(self, element_id: str) -> bool:
        return any(attrs.get("id") == element_id for _tag, attrs in self.tags)

    def by_id(self, element_id: str) -> dict[str, str | None]:
        found = [attrs for _tag, attrs in self.tags if attrs.get("id") == element_id]
        assert len(found) == 1, f"{len(found)} elements with id {element_id!r}"
        return found[0]


def elements_of(response) -> Elements:
    parsed = Elements()
    parsed.feed(response.content.decode())
    parsed.close()
    return parsed


def said(text: str) -> str:
    """Text as a reader sees it: whitespace run together."""
    return " ".join(text.split())


class RosterFullTest(BaseTestCase):
    """Every way onto a full roster is greyed and points at one line."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.login_as(self.dm)
        self.draft = BattleDraft.objects.create(created_by=self.dm, name="Full")
        # A shelf row and a party, so that every add on the page is drawn.
        member = create_character(self.dm, name="Aldwin")
        party = Party.objects.create(owner=self.dm, name="Company")
        PartyMembership.objects.create(party=party, character=member, added_by=self.dm)

    def fill(self):
        for _slot in range(MAX_COMBATANTS):
            add_draft_entry(self.draft, self.dm, kind="open_seat")

    def setup_page(self) -> Elements:
        return elements_of(
            self.client.get(reverse("battle:setup", args=[self.draft.pk]))
        )

    def test_a_full_roster_greys_every_add_and_says_why_beside_them(self):
        self.fill()
        page = self.setup_page()
        # Every button that puts an entry on the roster; "New team" names a
        # team, which a full roster still takes.
        onto_the_roster = {
            reverse("battle:setup-add", args=[self.draft.pk]),
            reverse("battle:setup-import-party", args=[self.draft.pk]),
        }
        adds = [
            add
            for add in page.with_class("setup-add-button")
            if add[IN_FORM] in onto_the_roster
        ]
        # Fighters, a shelf row, a party, a beast, a random beast, an open place.
        self.assertGreaterEqual(len(adds), 6)
        self.assertEqual({add[IN_FORM] for add in adds}, onto_the_roster)
        for add in adds:
            with self.subTest(add=add):
                self.assertIn("disabled", add)
                self.assertEqual(add.get("aria-describedby"), ROSTER_FULL_ID)
        self.assertEqual(page.by_id(ROSTER_FULL_ID)["class"], "setup-roster-full")
        self.assertEqual(
            said(page.text[ROSTER_FULL_ID]),
            words().battle_setup.roster_full.format(
                full=refusal_words().services.muster_full.format(most=MAX_COMBATANTS)
            ),
        )

    def test_a_roster_with_room_has_no_line_and_nothing_described(self):
        page = self.setup_page()
        self.assertFalse(page.holds(ROSTER_FULL_ID))
        for add in page.with_class("setup-add-button"):
            with self.subTest(add=add):
                self.assertNotIn("disabled", add)
                self.assertNotIn("aria-describedby", add)

    def test_the_shelf_drawn_again_by_its_search_points_at_the_same_line(self):
        """picker.js swaps the shelf's rows in; the page's line stays put."""
        self.fill()
        response = self.client.get(
            reverse("battle:setup-picker", args=[self.draft.pk, "characters"])
        )
        [add] = elements_of(response).with_class("setup-add-button")
        self.assertIn("disabled", add)
        self.assertEqual(add.get("aria-describedby"), ROSTER_FULL_ID)


class BeginBlockersTest(BaseTestCase):
    """ "Begin the battle" is described by the list of what stops it."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.login_as(self.dm)
        self.draft = BattleDraft.objects.create(created_by=self.dm, name="Bout")

    def begin(self) -> tuple[dict, Elements]:
        page = elements_of(
            self.client.get(reverse("battle:setup", args=[self.draft.pk]))
        )
        [button] = page.with_class("setup-begin")
        return button, page

    def test_an_empty_roster_greys_begin_and_ties_it_to_the_reasons(self):
        button, page = self.begin()
        self.assertIn("disabled", button)
        self.assertEqual(button["aria-describedby"], "setup-blockers")
        self.assertEqual(page.by_id("setup-blockers")["class"], "setup-blockers")
        self.assertTrue(said(page.text["setup-blockers"]))

    def test_a_roster_ready_to_begin_describes_nothing(self):
        for archetype in ("armoured fighter", "archer"):
            add_draft_entry(self.draft, self.dm, kind="fighter", archetype=archetype)
        button, page = self.begin()
        self.assertNotIn("disabled", button)
        self.assertNotIn("aria-describedby", button)
        self.assertFalse(page.holds("setup-blockers"))


class GuestNewBattleTest(GuestClientMixin):
    """A guest at the limit is told why "New battle" is greyed, beside it."""

    def test_the_greyed_button_is_described_by_the_limit(self):
        for index in range(GUEST_LIVE_BATTLE_CAP):
            self.start_draft_as_guest(name=f"Bout {index}")
        response = self.client.get(reverse("battle:list"))
        page = elements_of(response)
        [button] = [
            attributes
            for tag, attributes in page.tags
            if tag == "button" and "disabled" in attributes
        ]
        # The guest's standing line (#396), which a deleted battle's Restore
        # is described by too, in the sentence the create endpoint refuses on.
        self.assertEqual(button["aria-describedby"], "guest-standing-limit")
        self.assertEqual(
            page.text["guest-standing-limit"], response.context["creation_blocker"]
        )

    def test_a_guest_under_the_limit_has_nothing_described(self):
        page = elements_of(self.client.get(reverse("battle:list")))
        self.assertFalse(page.holds("guest-standing-limit"))
        self.assertFalse(
            [attrs for _tag, attrs in page.tags if "aria-describedby" in attrs]
        )


class RestartWithoutASnapshotTest(BaseTestCase):
    """Restart with nothing to restart from says so beside it, not in a title."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.login_as(self.dm)
        self.battle = create_battle(self.dm, name="Restart", count=2, seed=3)

    def restart(self) -> tuple[dict, Elements]:
        page = elements_of(
            self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        )
        return page.by_id("restart-battle"), page

    def test_no_snapshot_greys_restart_and_says_why_beside_it(self):
        Battle.objects.filter(pk=self.battle.pk).update(initial_state_json={})
        button, page = self.restart()
        self.assertIn("disabled", button)
        self.assertNotIn("title", button)
        self.assertEqual(button["aria-describedby"], "restart-why")
        self.assertEqual(
            said(page.text["restart-why"]),
            refusal_words().services.no_starting_snapshot,
        )

    def test_a_battle_that_can_restart_has_no_line(self):
        button, page = self.restart()
        self.assertNotIn("disabled", button)
        self.assertNotIn("aria-describedby", button)
        self.assertFalse(page.holds("restart-why"))
