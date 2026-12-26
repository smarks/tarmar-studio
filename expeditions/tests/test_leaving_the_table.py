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
#: The dict methods that change one in place, and the lookups that only read.
CHANGES_A_DICT = {"update", "pop", "popitem", "setdefault", "clear"}
LOOKS_UP = {"filter", "exclude", "get"}


def _named(node: ast.AST) -> str:
    """The last name of a call's function: ``delete`` of ``seats.delete()``."""
    return getattr(node, "attr", getattr(node, "id", ""))


def _is_the_field(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == FIELD


def _writes_the_field(node: ast.AST) -> bool:
    """Whether a node writes ``table_state``, or names it to a call that
    could: set, changed in place, passed by name or named in a string."""
    if isinstance(node, ast.Attribute | ast.Subscript) and not isinstance(
        node.ctx, ast.Load
    ):
        return _is_the_field(node) or _is_the_field(getattr(node, "value", node))
    if isinstance(node, ast.Constant):
        return node.value == FIELD
    if not isinstance(node, ast.Call):
        return False
    if (
        isinstance(node.func, ast.Attribute)
        and _is_the_field(node.func.value)
        and node.func.attr in CHANGES_A_DICT
    ):
        return True
    return _named(node.func) not in LOOKS_UP and any(
        keyword.arg == FIELD for keyword in node.keywords
    )


def _what_it_is(function: ast.AST, receiver: ast.expr) -> str:
    """What a call is made on, spelled out, with each name in it followed by
    what the function gives that name."""
    given: dict[str, str] = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.For | ast.comprehension):
            targets, value = [node.target], node.iter
        else:
            continue
        for target in targets:
            for name in ast.walk(target):
                if isinstance(name, ast.Name):
                    given[name.id] = given.get(name.id, "") + ast.unparse(value)
    return ast.unparse(receiver) + "".join(
        f" {given.get(name.id, '')}"
        for name in ast.walk(receiver)
        if isinstance(name, ast.Name)
    )


def ways_around(source: str) -> list[str]:
    """Each function of a module that writes a seat's table state, takes a
    seat away, or deletes what a seat goes with, other than by the shared
    way, and which of the three."""
    found = []
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef):
            continue
        calls = [node for node in ast.walk(function) if isinstance(node, ast.Call)]
        called = {_named(call.func) for call in calls}
        if function.name != WRITES_TABLE_STATE and any(
            _writes_the_field(node) for node in ast.walk(function)
        ):
            if function.name != IN_MEMORY or "save" in called:
                found.append(f"{function.name} writes {FIELD}")
        for call in calls:
            if _named(call.func) != "delete" or not isinstance(
                call.func, ast.Attribute
            ):
                continue
            deleted = _what_it_is(function, call.func.value).lower()
            if "pairing" in deleted or "workbench" in deleted:
                continue
            if "seat" in deleted:
                if function.name not in DELETES_SEATS:
                    found.append(f"{function.name} deletes a seat")
            elif LEAVES not in called:
                # A figure, an encounter, a membership: a seat goes with it.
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
            "def change():\n    leave_table(expedition, actor, [ref]); figure.delete()",
        ):
            with self.subTest(source=source):
                self.assertEqual(ways_around(source), [])
