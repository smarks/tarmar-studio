"""Leaving the combat table (tarmar-studio #546).

A target may leave while a combat workbench is aimed at them: on another
page, which the dashboard hears nothing of, or by a press of its own. The
workbench must take the next press all the same, whatever that press is, and
one who comes back is not shown with a response chosen before they left.

Last, the source itself is held to one way of writing what a seat keeps of
the table, and one way of leaving it, so that a new caller cannot forget
what goes with either.
"""

import ast
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from django.db import transaction
from django.test import SimpleTestCase

from characters.models import Character
from expeditions import combat, damage_set, encounters, seating, services, workbench
from expeditions.models import (
    KIND_FIGHT_CLOSED,
    Expedition,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.panels import ARRANGED_PANELS
from expeditions.seating import DEFENDING, member_ref
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words
from parties.models import Party, PartyMembership, seat_character

from .test_create_character import CreateCharacterTestCase
from .test_resolve import Named
from .test_workbench_resolve import DAMAGE_FACE
from .test_workbench_stances import TheLastActIsShownTestCase


class MiraIsTheTargetTestCase(TheLastActIsShownTestCase):
    """The wolf's attack on Mira chosen on the workbench."""

    def aim_at_mira(self, stance: str = "", response: str = "") -> None:
        """Set the wolf's attack against Mira, who holds a stance or none,
        with a response chosen for her or none touched."""
        if stance:
            combat.set_stance(
                self.expedition.pk, self.game_master, self.mira_ref, stance, True
            )
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=self.mira_ref)
        self.change(letter=self.the_attack(read).letter)
        if response:
            self.answers(response)

    def leaves_on_the_party_page(self) -> None:
        self.party.memberships.get(character=self.mira).delete()

    @contextmanager
    def taken_back(self) -> Iterator[None]:
        """Take back what the block did to the records, though it failed, so
        that each case starts from the same table."""
        before = transaction.savepoint()
        try:
            yield
        finally:
            transaction.savepoint_rollback(before)

    def comes_back(self) -> None:
        services.add_member(self.expedition.pk, self.game_master, self.mira.pk)


class TheWorkbenchAfterItsTargetHasLeftTest(MiraIsTheTargetTestCase):
    """Mira, defending, leaves on the party's own page. The workbench's is
    the first press the table hears after it: nothing has cleared her seat."""

    #: What the draft keeps of her response: none touched, None, a stance.
    RESPONSES = ("", workbench.RESPONSE_NONE, DEFENDING)

    @contextmanager
    def mira_gone(self, response: str) -> Iterator[None]:
        """Inside the block she has left; it is all taken back after it."""
        with self.taken_back():
            self.aim_at_mira(DEFENDING, response)
            self.leaves_on_the_party_page()
            yield

    def test_an_actor_no_actor_and_a_target_can_be_chosen(self):
        for given, chosen in (
            ({"actor": self.kael_ref}, (self.kael_ref, "")),
            ({"actor": ""}, ("", "")),
            (
                {"actor": self.wolf_ref, "target": self.kael_ref},
                (self.wolf_ref, self.kael_ref),
            ),
        ):
            for response in self.RESPONSES:
                with (
                    self.subTest(given=given, response=response),
                    self.mira_gone(response),
                ):
                    self.assertTrue(Seat.objects.filter(member=self.mira).exists())
                    read = self.choose(**given)
                    self.assertEqual((read.actor, read.target), chosen)
                    self.assertFalse(Seat.objects.filter(member=self.mira).exists())

    def test_next_actor_moves_on(self):
        for response in self.RESPONSES:
            with self.subTest(response=response), self.mira_gone(response):
                read = self.read()
                self.assertEqual(read.next_actor_why_not, "")
                moved = workbench.next_actor(
                    self.expedition.pk, self.game_master, read.mark
                )
                self.assertEqual(moved.actor, read.next_actor)

    def test_the_dice_and_resolve_ask_for_a_target_as_the_page_does(self):
        """Refused for what the page says is missing, and not as a page out
        of date, which this one is not."""
        for name, press in (
            (
                "state",
                lambda mark: workbench.state_held_die(
                    self.expedition.pk, self.game_master, mark, 10, 0, ""
                ),
            ),
            (
                "roll",
                lambda mark: workbench.roll_dice(
                    self.expedition.pk, self.game_master, mark, 0, ""
                ),
            ),
            (
                "resolve",
                lambda mark: workbench.resolve_chosen(
                    self.expedition.pk, self.game_master, mark, 0, ""
                ),
            ),
        ):
            for response in self.RESPONSES:
                with (
                    self.subTest(press=name, response=response),
                    self.mira_gone(response),
                ):
                    with self.assertRaises(ExpeditionRefusal) as refused:
                        press(self.read().mark)
                    self.assertEqual(
                        str(refused.exception), words().workbench.choose_target_first
                    )

    def test_a_page_drawn_before_they_left_is_refused_once_and_drawn_again(self):
        self.aim_at_mira(DEFENDING)
        before = self.read().mark
        self.leaves_on_the_party_page()
        with self.assertRaises(MovedOn) as refused:
            workbench.choose(
                self.expedition.pk, self.game_master, before, {"actor": self.kael_ref}
            )
        self.assertEqual(refused.exception.panels, ARRANGED_PANELS)
        self.assertEqual(self.choose(actor=self.kael_ref).actor, self.kael_ref)


class EveryOtherPressAfterAFighterHasLeftTest(MiraIsTheTargetTestCase):
    """The other presses that take whoever has left off the table and then
    compare what their page showed: each is the first press after Mira, with
    a stance, a pairing and an open fight, has left on the party's page, and
    is taken as the page drawn since shows it."""

    def mira_leaves_with_everything(self) -> None:
        mira = self.seat(member=self.mira, **{DEFENDING: True})
        Seat.objects.filter(pk=mira.pk).update(
            started_pools={services.STARTED_FATIGUE: 1, services.STARTED_BODY: 1}
        )
        Pairing.objects.create(
            expedition=self.expedition,
            attacker=self.seat(figure=self.wolf),
            target=mira,
        )
        self.leaves_on_the_party_page()

    def start_the_dice_over(self) -> bool:
        pairing = self.expedition.pairings.get(attacker__member=self.kael)
        return combat.start_over(
            self.expedition.pk,
            self.game_master,
            pairing.pk,
            combat.stated_mark(pairing.stated),
        )

    def assert_it_cleared_her(self) -> None:
        self.assertFalse(Seat.objects.filter(member=self.mira).exists())
        self.assertIn(KIND_FIGHT_CLOSED, self.kinds())

    def test_dice_stated_and_rolled(self):
        for hold in (
            lambda: self.state(self.hit()),
            lambda: self.roll(Named((self.hit(),), (DAMAGE_FACE,))),
        ):
            self.attack_chosen()
            self.answers(workbench.RESPONSE_NONE)
            self.mira_leaves_with_everything()
            self.assertTrue(hold().held)
            self.assert_it_cleared_her()
            self.start_the_dice_over()
            self.comes_back()

    def test_resolve_and_the_damage_set_by_hand(self):
        self.attack_chosen()
        self.answers(workbench.RESPONSE_NONE)
        self.mira_leaves_with_everything()
        action = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assert_it_cleared_her()
        self.comes_back()
        self.mira_leaves_with_everything()
        shown = damage_set.setting(
            Expedition.objects.get(pk=self.expedition.pk), action
        )
        assert shown is not None
        self.assertEqual(shown.why_not, "")
        damage_set.set_damage(
            self.expedition.pk, self.game_master, action.sequence, shown.seen, 0, 0
        )
        self.assert_it_cleared_her()

    def test_start_over(self):
        self.attack_chosen()
        self.answers(workbench.RESPONSE_NONE)
        self.state(self.hit())
        self.mira_leaves_with_everything()
        self.assertTrue(self.start_the_dice_over())
        self.assert_it_cleared_her()

    def test_a_stance_and_make_ready(self):
        self.mira_leaves_with_everything()
        self.takes(DEFENDING)
        self.assert_it_cleared_her()
        self.comes_back()
        self.mira_leaves_with_everything()
        # Kael's last shot spent, which his card offers to put right.
        self.seat(member=self.kael, last_shot_spent=True)
        card = next(
            card
            for card in combat.combat_table(
                Expedition.objects.get(pk=self.expedition.pk)
            ).party
            if card.ref == self.kael_ref
        )
        assert card.ready is not None
        combat.make_ready(
            self.expedition.pk, self.game_master, self.kael_ref, card.ready.seen
        )
        self.assert_it_cleared_her()

    def test_initiative_rolled_and_set_and_the_next_turn(self):
        self.next_turn()
        self.comes_back_after_leaving()
        self.roll_initiative_as_shown()
        self.assert_it_cleared_her()
        self.comes_back()
        self.next_turn()
        self.mira_leaves_with_everything()
        table = combat.combat_table(Expedition.objects.get(pk=self.expedition.pk))
        entry = next(
            one for one in table.initiative.entries if one.ref == self.kael_ref
        )
        combat.set_initiative(
            self.expedition.pk,
            self.game_master,
            table.initiative.mark,
            self.kael_ref,
            entry.total + 1,
        )
        self.assert_it_cleared_her()
        self.comes_back()
        self.mira_leaves_with_everything()
        self.next_turn()
        self.assert_it_cleared_her()

    def comes_back_after_leaving(self) -> None:
        """A turn whose initiative was taken back, and Mira gone since."""
        offered = self.shown_undo()
        assert offered is not None
        self.undo_last()
        self.mira_leaves_with_everything()


class AResponseGoesWithWhoeverLeavesTest(MiraIsTheTargetTestCase):
    """However a fighter leaves the table, a response chosen for them goes
    too, whether they held a stance, a seat, or neither."""

    CASES = (
        ("", DEFENDING),
        ("", workbench.RESPONSE_NONE),
        (DEFENDING, DEFENDING),
        (DEFENDING, workbench.RESPONSE_NONE),
        (DEFENDING, ""),
    )

    def removed(self) -> None:
        services.remove_member(self.expedition.pk, self.game_master, self.mira.pk)

    def added_back_unheard_of(self) -> None:
        """Out on the party's page, and added back on the dashboard with no
        press at the table between."""
        self.leaves_on_the_party_page()
        self.comes_back()
        # Taken from the table as she was added, not at the next press.
        self.assertFalse(Seat.objects.filter(member=self.mira).exists())
        self.assertEqual(self.draft().response, "")

    def added_back_on_the_party_page(self) -> None:
        """Out and in again, both on the party's page: the dashboard hears
        of neither."""
        self.leaves_on_the_party_page()
        seat_character(self.party, self.mira.pk, by=self.game_master)

    def back_with_the_next_party(self) -> None:
        """The party deleted, and another that has her chosen."""
        other = Party.objects.create(name="The Others", owner=self.game_master)
        for member in (self.kael, self.mira):
            seat_character(other, member.pk, by=self.game_master)
        # In it all along, so that nothing but the choosing can tell.
        PartyMembership.objects.filter(party=other).update(
            added_at=self.expedition.created_at
        )
        Party.objects.filter(pk=self.party.pk).delete()
        services.choose_party(self.expedition.pk, self.game_master, other.pk)

    def left_and_heard_of(self) -> None:
        self.leaves_on_the_party_page()
        self.takes(combat.PRONE)
        self.lets_go(combat.PRONE)

    def test_a_member_removed_or_gone_and_back_has_no_response_shown(self):
        for leave in (self.removed, self.left_and_heard_of):
            for stance, response in self.CASES:
                with (
                    self.subTest(leave=leave.__name__, held=stance, chosen=response),
                    self.taken_back(),
                ):
                    self.aim_at_mira(stance, response)
                    leave()
                    self.assertEqual(self.draft().response, "")
                    self.comes_back()
                    read = self.read()
                    self.assertEqual((read.target, read.response), (self.mira_ref, ""))
                    self.assertEqual(
                        read.resolve_why_not, words().workbench.choose_response_first
                    )

    def test_one_back_before_the_table_heard_is_as_one_never_seated(self):
        """The first page drawn after shows neither the stance nor the
        response she left with, and the first press from it is taken."""
        for back in (
            self.added_back_unheard_of,
            self.added_back_on_the_party_page,
            self.back_with_the_next_party,
        ):
            for stance, response in self.CASES:
                with (
                    self.subTest(back=back.__name__, held=stance, chosen=response),
                    self.taken_back(),
                ):
                    self.aim_at_mira(stance, response)
                    back()
                    read = self.read()
                    self.assertEqual((read.target, read.response), (self.mira_ref, ""))
                    (card,) = (
                        card
                        for card in combat.combat_table(self.expedition).party
                        if card.ref == self.mira_ref
                    )
                    assert card.figure is not None
                    self.assertFalse(card.figure.defending)
                    self.assertEqual(self.change(modifier="1").response, "")
                    self.assertEqual(self.draft().response, "")
                    self.assertFalse(Seat.objects.filter(member=self.mira).exists())

    def test_one_who_never_left_keeps_the_seat_and_the_response(self):
        """Somebody else added to the party says nothing of her."""
        self.aim_at_mira(DEFENDING, workbench.RESPONSE_NONE)
        self.party.memberships.get(character=self.kael).delete()
        seat_character(self.party, self.kael.pk, by=self.game_master)
        self.assertEqual(self.change(modifier="1").response, workbench.RESPONSE_NONE)
        self.assertTrue(Seat.objects.filter(member=self.mira).exists())

    def test_a_figure_s_goes_with_it(self):
        (encounter,) = self.expedition.encounters.all()
        for leave in (
            lambda: encounters.remove_figure(
                self.expedition.pk, self.game_master, self.stood.pk
            ),
            lambda: encounters.clear_encounter(
                self.expedition.pk, self.game_master, self.stood.encounter_id
            ),
            self.undo_last,
        ):
            (self.stood,) = self.stand()
            self.assertNotEqual(self.stood.encounter_id, encounter.pk)
            ref = seating.figure_ref(self.stood.pk)
            self.choose(actor=self.kael_ref)
            read = self.choose(actor=self.kael_ref, target=ref)
            self.change(letter=self.the_attack(read).letter)
            self.answers(workbench.RESPONSE_NONE)
            leave()
            self.assertEqual((self.draft().target, self.draft().response), (ref, ""))


class AMadeCharacterTakenBackTest(CreateCharacterTestCase):
    def test_the_response_chosen_for_them_goes(self):
        """Undoing a character made for the party takes them out as Remove
        does; one somebody has taken up is kept, and can be added again."""
        character = self.made(self.make())
        Workbench.objects.create(
            expedition=self.expedition,
            game_master=self.game_master,
            actor=member_ref(self.kael.pk),
            target=member_ref(character.pk),
            response=DEFENDING,
        )
        self.undo()
        self.assertTrue(Character.objects.filter(pk=character.pk).exists())
        self.assertEqual(Workbench.objects.get().response, "")


#: The one function that writes what a seat keeps of the table, and the two
#: that delete a seat: whoever sat in it leaves, or stays with nothing kept.
WRITES_TABLE_STATE = "keep_table_state"
LEAVES = "leave_table"
DELETES_SEATS = {LEAVES, "hand_back_seats"}
#: Lays scratch figures from seats changed in memory. It may save nothing.
IN_MEMORY = "_laid_before"
FIELD = "table_state"
#: The dict methods that change one in place.
CHANGES_A_DICT = {"update", "pop", "popitem", "setdefault", "clear"}
#: The calls that write a row's fields, given them by keyword; and the two
#: given a field's name outright.
WRITES_BY_KEYWORD = {"Seat", "create", "get_or_create", "update_or_create", "update"}
WRITES_BY_NAME = {"setattr", "bulk_update"}
#: What a name along ``expedition.seats.filter(...)`` or ``pairing.target``
#: says the thing is: a seat, or something a seat is deleted with.
SEATS = {"seat", "seats", "attacker", "target"}
TAKES_A_SEAT_WITH_IT = {
    *("figure", "figures", "encounter", "encounters"),
    *("membership", "memberships", "partymembership"),
    *("member", "character", "characters"),
}


def _called(call: ast.Call) -> str:
    """The last name of what is called: ``delete`` of ``seats.delete()``."""
    return getattr(call.func, "attr", getattr(call.func, "id", ""))


def _is_the_field(node: ast.AST, aliases: set[str]) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == FIELD) or (
        isinstance(node, ast.Name) and node.id in aliases
    )


def _names_the_field(nodes: list[ast.expr]) -> bool:
    return any(
        isinstance(node, ast.Constant) and node.value == FIELD
        for given in nodes
        for node in ast.walk(given)
    )


def _writes_the_field(node: ast.AST, aliases: set[str]) -> bool:
    """Whether a node writes ``table_state``: sets it, changes it in place,
    under its own name or one given to it, or hands it to a call that
    writes."""
    if isinstance(node, ast.Attribute):
        return node.attr == FIELD and not isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.Subscript):
        return _is_the_field(node.value, aliases) and not isinstance(node.ctx, ast.Load)
    if not isinstance(node, ast.Call):
        return False
    called = _called(node)
    if isinstance(node.func, ast.Attribute) and called in CHANGES_A_DICT:
        if _is_the_field(node.func.value, aliases):
            return True
    by_keyword = [keyword.value for keyword in node.keywords]
    return (
        (called == "save" and _names_the_field(by_keyword))
        or (called in WRITES_BY_NAME and _names_the_field([*node.args, *by_keyword]))
        or (
            called in WRITES_BY_KEYWORD
            and any(keyword.arg == FIELD for keyword in node.keywords)
        )
    )


def _along(node: ast.AST, given: dict[str, ast.expr]) -> Iterator[str]:
    """The names along what a call is made on, the last first, leaving out
    what is handed to the calls among them; then those along what the
    function gave the first name."""
    while isinstance(node, ast.Attribute | ast.Call | ast.Subscript):
        if isinstance(node, ast.Attribute):
            yield node.attr.lower()
            node = node.value
        else:
            node = node.func if isinstance(node, ast.Call) else node.value
    if isinstance(node, ast.Name):
        yield node.id.lower()
        if node.id in given:
            rest = {name: value for name, value in given.items() if name != node.id}
            yield from _along(given[node.id], rest)


def ways_around(source: str) -> list[str]:
    """Each function of a module that writes a seat's table state, deletes a
    seat, or deletes what a seat goes with, other than by the shared way,
    and which of the three.

    It reads names, not types, one function at a time: a seat under a name
    that says nothing of it, handed from elsewhere, is not seen."""
    found = []
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef):
            continue
        nodes = list(ast.walk(function))
        given = {
            target.id: node.value if isinstance(node, ast.Assign) else node.iter
            for node in nodes
            if isinstance(node, ast.Assign | ast.For)
            for target in (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            if isinstance(target, ast.Name)
        }
        aliases = {name for name, value in given.items() if _is_the_field(value, set())}
        calls = [node for node in nodes if isinstance(node, ast.Call)]
        called = {_called(call) for call in calls}
        allowed = function.name == WRITES_TABLE_STATE or (
            function.name == IN_MEMORY and "save" not in called
        )
        if not allowed and any(_writes_the_field(node, aliases) for node in nodes):
            found.append(f"{function.name} writes {FIELD}")
        for call in calls:
            if _called(call) != "delete" or not isinstance(call.func, ast.Attribute):
                continue
            kind = next(
                (
                    name
                    for name in _along(call.func.value, given)
                    if name in SEATS | TAKES_A_SEAT_WITH_IT
                ),
                "",
            )
            if kind in SEATS and function.name not in DELETES_SEATS:
                found.append(f"{function.name} deletes a seat")
            elif kind in TAKES_A_SEAT_WITH_IT and LEAVES not in called:
                found.append(f"{function.name} deletes without {LEAVES}")
    return found


class OneWayToWriteAndOneToLeaveTest(SimpleTestCase):
    def test_the_dashboard_s_own_source_has_no_way_around(self):
        source = Path(seating.__file__).parent
        self.assertEqual(
            {
                path.name: around
                for path in sorted(source.glob("*.py"))
                if (around := ways_around(path.read_text()))
            },
            {},
        )

    def test_each_way_around_is_seen(self):
        for body in (
            "seat.table_state = kept; seat.save()",
            "seat.table_state, left = put_back()",
            "seat.table_state['dodging'] = True",
            "del seat.table_state['dodging']",
            "seat.table_state.pop('dodging', None)",
            "seat.table_state |= kept",
            "seat.save(update_fields=['table_state'])",
            "expedition.seats.update(table_state={})",
            "Seat.objects.create(member=member, table_state=kept)",
            "Seat.objects.bulk_update(seats, ['table_state'])",
            "setattr(seat, 'table_state', kept)",
            "state = seat.table_state; state['dodging'] = True; seat.save()",
        ):
            with self.subTest(body=body):
                self.assertEqual(
                    ways_around(f"def change():\n    {body}"),
                    ["change writes table_state"],
                )
        for body in (
            "seat.delete()",
            "expedition.seats.all().delete()",
            "gone = expedition.seats.filter(member=member); gone.delete()",
            "gone = Seat.objects.filter(member=member); gone.delete()",
            "Seat.objects.filter(pk=pairing.target_id).delete()",
            "pairing.target.delete()",
        ):
            with self.subTest(body=body):
                self.assertEqual(
                    ways_around(f"def change():\n    {body}"),
                    ["change deletes a seat"],
                )
        self.assertEqual(
            ways_around("def change():\n    figure.delete()"),
            ["change deletes without leave_table"],
        )
        self.assertEqual(
            ways_around(
                "def _laid_before():\n    seat.table_state = kept\n    seat.save()"
            ),
            ["_laid_before writes table_state"],
        )

    def test_reading_and_the_shared_ways_are_let_be(self):
        for source in (
            "def read():\n    return seat.table_state.get('dodging')",
            "def read():\n    return expedition.seats.exclude(table_state={})",
            "def change():\n    keep_table_state(seat, kept)",
            "def change():\n    pairing.delete()",
            "def change():\n    expedition.pairings.filter(attacker=seat).delete()",
            "def change():\n    cache.delete(key)",
            "def change():\n    event.delete()",
            "def change():\n    expedition.delete()",
            "def read():\n    return Seat.objects.only('table_state')",
            "def read():\n    return expedition.seats.exclude(Q(table_state={}))",
            "def change():\n    leave_table(expedition, actor, [ref]); figure.delete()",
        ):
            with self.subTest(source=source):
                self.assertEqual(ways_around(source), [])
