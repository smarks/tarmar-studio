"""One roll and two requests for it at once, each on a connection of its own
(tarmar-studio #561).

Two tabs accept the same roll or the same action, or one throws what is due
while the other accepts: the lock on the expedition's row puts them in turn. A
page with nothing to throw or delete takes no lock and waits for nobody. Only
Postgres takes that lock, so only Postgres can show either (issue #436).
"""

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from django.db import connection, transaction
from django.test import TransactionTestCase

from battle.services import _write_back
from characters import services as character_services
from characters.models import Character
from common.test_helpers import FacesRoller
from expeditions import (
    action_due,
    due,
    encounters,
    initiative,
    services,
    undo,
    workbench,
)
from expeditions.models import (
    KIND_ACTION,
    KIND_INITIATIVE_ROLLED,
    KIND_SURVIVAL_SAVE,
    KIND_UNDONE,
    ActionDue,
    Expedition,
    ExpeditionEvent,
    RollDue,
    Seat,
)
from expeditions.services import STARTED_BODY, STARTED_FATIGUE, MovedOn
from expeditions.wording import words
from gm.models import GMSession
from parties.models import Party, PartyMembership, seat_character

from .helpers import begin_next_turn
from .test_held_dice import HeldDiceTestCase
from .test_resolve import Named

#: How long the second request is given to reach the lock, or to end once it
#: is let go. Passing it fails the test; nothing waits it out.
PATIENCE_SECONDS = 30
#: Backends of this database waiting for a lock another holds.
WAITING_FOR_A_LOCK = """
    SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'
"""


class ChosenTestCase(HeldDiceTestCase):
    """The wolf's attack on Kael chosen, and the turn's initiative in."""

    def setUp(self) -> None:
        super().setUp()
        self.roll_initiative_as_shown()
        self.chosen()

    def fresh(self) -> Expedition:
        return Expedition.objects.get(pk=self.expedition.pk)


@pytest.mark.postgres
class TwoConnectionsTest(TransactionTestCase):
    """The wolf's attack on Kael chosen, committed where a second connection
    reads it. By hand, against a throwaway server, with the
    ``prod`` group::

        DATABASE_URL=postgres://user@127.0.0.1:5499/postgres \\
            uv run --group prod pytest -m postgres -n0 --no-cov
    """

    def setUp(self) -> None:
        self.assertEqual(connection.vendor, "postgresql", "run it on Postgres")
        # The table the other tests of a roll are set at. Their class rolls
        # its transaction back, which would hide it from the second
        # connection, so only what it sets up is borrowed.
        self.table = ChosenTestCase()
        self.addCleanup(self.table.doCleanups)
        self.table.setUp()

    def while_held(
        self,
        first: Callable[[], Any],
        second: Callable[[], Any],
        then: Callable[[], Any] = lambda: None,
    ) -> Any:
        """Run ``first``, start ``second`` on another connection, and commit
        ``first`` once ``second`` is waiting for its lock; with ``then``, run
        that beside ``first`` before the commit, while ``second`` waits.

        Returns:
            What ``second`` returned, or the exception it raised.
        """
        ended: list[Any] = []

        def run_second() -> None:
            try:
                ended.append(second())
            except Exception as error:  # noqa: BLE001 - handed to the test
                ended.append(error)
            finally:
                connection.close()

        other = threading.Thread(target=run_second, daemon=True)
        with transaction.atomic():
            first()
            other.start()
            self.wait_for_the_lock(other)
            then()
        other.join(PATIENCE_SECONDS)
        self.assertFalse(other.is_alive(), "the second request never ended")
        return ended[0]

    def wait_for_the_lock(self, other: threading.Thread) -> None:
        """Return once the other connection waits for this one's lock."""
        give_up = time.monotonic() + PATIENCE_SECONDS
        while time.monotonic() < give_up:
            with connection.cursor() as cursor:
                # Statistics are read once in a transaction unless let go.
                cursor.execute("SELECT pg_stat_clear_snapshot()")
                cursor.execute(WAITING_FOR_A_LOCK)
                if cursor.fetchone()[0]:
                    return
            self.assertTrue(other.is_alive(), "the second request did not wait")
        self.fail("the second request never reached the lock")

    def ensure(self) -> tuple[RollDue, ...]:
        return due.ensure(self.table.fresh(), self.table.game_master)

    def draw(self) -> due.BenchDrawn:
        return due.bench_drawn(self.table.fresh(), self.table.game_master)

    def test_a_roll_ensured_while_it_is_taken_is_not_thrown_again(self) -> None:
        """What a page with something to write does under the lock."""
        rolls = self.initiative_owed()
        ensured = self.while_held(lambda: self.accept_initiative(rolls[0]), self.ensure)
        self.assertIsInstance(ensured, tuple)
        self.assertEqual([row.key for row in ensured], [roll.key for roll in rolls[1:]])
        self.assertEqual(RollDue.objects.count(), len(rolls) - 1)

    def test_an_action_s_dice_two_windows_throw_are_thrown_once(self) -> None:
        def throw(*faces: int) -> action_due.ActionReading | None:
            return action_due.throw(
                self.table.expedition.pk,
                self.table.game_master,
                roller=Named(*((face,) for face in faces)),
            )

        first: list[Any] = []
        second = self.while_held(
            lambda: first.append(throw(self.table.hit(), 3)), throw
        )
        self.assertEqual([second], first)
        self.assertEqual(ActionDue.objects.get().revision, 1)

    def action_page(self) -> action_due.Shown:
        """The wolf's bite with its dice thrown, as two windows show it."""
        action_due.throw(
            self.table.expedition.pk,
            self.table.game_master,
            roller=Named((self.table.hit(),), (3,)),
        )
        read = workbench.reading(self.table.fresh(), self.table.game_master)
        drawn = action_due.reading(self.table.fresh(), read)
        assert drawn is not None
        return action_due.Shown(read.mark, drawn.key, drawn.revision, drawn.result)

    def test_an_action_two_windows_accept_is_taken_once(self) -> None:
        page = self.action_page()

        def accept() -> ExpeditionEvent:
            return action_due.accept(
                self.table.expedition.pk, self.table.game_master, page, {}
            )

        refused = self.while_held(accept, accept)
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(self.table.kinds().count(KIND_ACTION), 1)
        self.assertFalse(ActionDue.objects.exists())

    def test_an_action_rolled_again_while_an_accept_waits_is_not_taken(self) -> None:
        page = self.action_page()
        press = (self.table.expedition.pk, self.table.game_master, page)
        refused = self.while_held(
            lambda: action_due.roll(*press, "1-damage-1", roller=Named((5,))),
            lambda: action_due.accept(*press, {}),
        )
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(str(refused), words().action_panel.moved_on)
        self.assertNotIn(KIND_ACTION, self.table.kinds())

    def test_a_page_with_nothing_to_write_waits_for_no_lock(self) -> None:
        """Drawn while another tab accepts a roll, it shows the roll as it
        still stood. Pressed after, that roll is refused, and the page then
        drawn shows the rest."""
        rolls = self.initiative_owed()
        drawn: list[due.BenchDrawn] = []

        def draw() -> None:
            try:
                drawn.append(self.draw())
            finally:
                connection.close()

        def keys(page: due.BenchDrawn) -> list[str]:
            assert page.initiative is not None
            return [roll.key for roll in page.initiative.rolls]

        other = threading.Thread(target=draw, daemon=True)
        with transaction.atomic():
            self.accept_initiative(rolls[0])
            other.start()
            other.join(PATIENCE_SECONDS)
            self.assertFalse(other.is_alive(), "the page waited for the lock")
        (behind,) = drawn
        self.assertEqual(keys(behind), [roll.key for roll in rolls])
        with self.assertRaises(MovedOn):
            self.accept_initiative(rolls[0])
        self.assertEqual(keys(self.draw()), [roll.key for roll in rolls[1:]])

    def test_a_roll_taken_while_it_is_ensured_is_the_one_shown(self) -> None:
        """The roll is found and left, so what the other tab accepts still
        stands."""
        rolls = self.initiative_owed()
        line = self.while_held(self.ensure, lambda: self.accept_initiative(rolls[0]))
        self.assertIsInstance(line, ExpeditionEvent)
        self.assertEqual(self.rolled(), 1)

    def test_two_pages_drawn_at_once_show_one_throw(self) -> None:
        begin_next_turn(self.table.expedition.pk, self.table.game_master, 0)
        drawn: list[due.BenchDrawn] = []

        def draw() -> due.BenchDrawn:
            drawn.append(self.draw())
            return drawn[-1]

        second = self.while_held(draw, draw)
        self.assertEqual(second.initiative, drawn[0].initiative)
        self.assertEqual(RollDue.objects.count(), 3)

    def test_two_presses_of_undo_at_once_take_back_one_line(self) -> None:
        """Both pages offered the newest line; the older is not taken too."""
        table = self.table
        older, newer = (
            encounters.remove_figure(table.expedition.pk, table.game_master, figure.pk)
            for figure in table.stand(2)
        )

        def press() -> Any:
            return undo.undo(table.expedition.pk, table.game_master, newer.sequence)

        refused = self.while_held(press, press)
        self.assertIsInstance(refused, MovedOn)
        for line in (older, newer):
            line.refresh_from_db()
        self.assertIsNotNone(newer.undone_at)
        self.assertEqual((older.undone_at, older.undoable), (None, True))
        self.assertEqual(table.expedition.events.filter(kind=KIND_UNDONE).count(), 1)

    def put_back_and_add(self) -> tuple[Callable[[], Any], Callable[[], Any]]:
        """Kael removed on the dashboard: the undo of that, and an add of him
        on the party's own page."""
        table = self.table
        line = services.remove_member(
            table.expedition.pk, table.game_master, table.kael.pk
        )
        return (
            lambda: undo.undo(table.expedition.pk, table.game_master, line.sequence),
            lambda: seat_character(table.party, table.kael.pk, by=table.player),
        )

    def test_a_member_put_back_while_the_party_s_page_adds_them_is_in_once(
        self,
    ) -> None:
        put_back, add = self.put_back_and_add()
        _kael, added = self.while_held(put_back, add)
        self.assertFalse(added)
        self.assertEqual(self.table.party.memberships.count(), 2)

    def test_a_member_added_on_the_party_s_page_while_undo_waits_stays(self) -> None:
        put_back, add = self.put_back_and_add()
        refused = self.while_held(add, put_back)
        self.assertIsInstance(refused, services.ExpeditionRefusal)
        self.assertEqual(
            str(refused), words().refusals.undo_back_in_party.format(name="Kael")
        )
        self.assertEqual(self.table.party.memberships.count(), 2)

    def initiative_owed(self) -> list[due.RollShown]:
        """Next turn pressed: the rolls owed as a page then shows them."""
        begin_next_turn(self.table.expedition.pk, self.table.game_master, 0)
        drawn = self.draw().initiative
        assert drawn is not None
        return [
            due.RollShown(roll.key, roll.value, roll.mark, roll.sends[due.ASKED])
            for roll in drawn.rolls
        ]

    def accept_all_initiative(self, rolls: list[due.RollShown]) -> Any:
        return due.accept_all_initiative(
            self.table.expedition.pk, self.table.game_master, rolls
        )

    def accept_initiative(self, roll: due.RollShown) -> Any:
        return due.accept_initiative(
            self.table.expedition.pk, self.table.game_master, roll
        )

    def roll_again(self, roll: due.RollShown) -> Any:
        return due.reroll(
            self.table.expedition.pk, self.table.game_master, roll.key, roll.shown
        )

    def rolled(self) -> int:
        """How many fighters' initiative is kept for the turn."""
        return len(initiative.of_turn(self.table.fresh()) or [])

    def initiative_lines(self) -> int:
        return self.table.expedition.events.filter(kind=KIND_INITIATIVE_ROLLED).count()

    def test_a_set_two_game_masters_accept_is_taken_once(self) -> None:
        rolls = self.initiative_owed()
        another = self.table.create_dm(username="another-gm")
        before = self.initiative_lines()
        refused = self.while_held(
            lambda: self.accept_all_initiative(rolls),
            lambda: due.accept_all_initiative(self.table.expedition.pk, another, rolls),
        )
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(self.initiative_lines(), before + 1)
        self.assertFalse(RollDue.objects.exists())

    def test_one_accepted_while_the_set_waits_refuses_the_set_whole(self) -> None:
        rolls = self.initiative_owed()
        before = self.initiative_lines()
        refused = self.while_held(
            lambda: self.accept_initiative(rolls[0]),
            lambda: self.accept_all_initiative(rolls),
        )
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(str(refused), words().refusals.initiative_fighters_moved_on)
        self.assertEqual((self.rolled(), self.initiative_lines()), (1, before + 1))
        self.assertEqual(
            set(RollDue.objects.values_list("key", flat=True)),
            {roll.key for roll in rolls[1:]},
        )

    def test_the_last_two_of_the_party_at_once_take_the_fold_once(self) -> None:
        """Neither page knew its roll was the last: the second finds it is,
        once the first is in, and takes the fold it sent."""
        kael, mira, wolf = self.initiative_owed()
        another = self.table.create_dm(username="another-gm")
        before = self.initiative_lines()

        def accept(game_master: Any, roll: due.RollShown) -> Any:
            return due.accept_initiative(
                self.table.expedition.pk, game_master, roll, [wolf]
            )

        line = self.while_held(
            lambda: accept(self.table.game_master, kael), lambda: accept(another, mira)
        )
        self.assertEqual(line.kind, KIND_INITIATIVE_ROLLED)
        self.assertEqual((self.rolled(), self.initiative_lines()), (3, before + 2))
        self.assertFalse(RollDue.objects.exists())

    def test_the_others_two_presses_take_at_once_are_taken_once(self) -> None:
        self.accept_all_initiative(self.initiative_owed())
        self.table.stand()
        before = self.initiative_lines()

        def take() -> Any:
            return due.take_the_others_initiative(
                self.table.expedition.pk, self.table.game_master
            )

        self.assertIsNone(self.while_held(take, take))
        self.assertEqual((self.rolled(), self.initiative_lines()), (4, before + 1))

    def test_the_set_accepted_while_one_waits_refuses_the_one(self) -> None:
        rolls = self.initiative_owed()
        before = self.initiative_lines()
        refused = self.while_held(
            lambda: self.accept_all_initiative(rolls),
            lambda: self.accept_initiative(rolls[0]),
        )
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(str(refused), words().roll.moved_on)
        self.assertEqual(
            (self.rolled(), self.initiative_lines()), (len(rolls), before + 1)
        )

    def test_one_rolled_again_while_the_set_waits_refuses_the_set_whole(self) -> None:
        rolls = self.initiative_owed()
        before = self.initiative_lines()
        refused = self.while_held(
            lambda: self.roll_again(rolls[0]),
            lambda: self.accept_all_initiative(rolls),
        )
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(str(refused), words().roll.moved_on)
        self.assertEqual((self.rolled(), self.initiative_lines()), (0, before))
        self.assertEqual(RollDue.objects.count(), len(rolls))

    def test_the_set_accepted_while_a_roll_again_waits_refuses_the_roll(self) -> None:
        rolls = self.initiative_owed()
        before = self.initiative_lines()
        refused = self.while_held(
            lambda: self.accept_all_initiative(rolls),
            lambda: self.roll_again(rolls[0]),
        )
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(
            (self.rolled(), self.initiative_lines()), (len(rolls), before + 1)
        )
        self.assertFalse(RollDue.objects.exists())

    def both_dying_in_another_expedition(self) -> Expedition:
        """Kael and Mira both dying, and members of a second party too, which
        lists them the other way round."""
        self.low, self.high = sorted(
            (self.table.kael, self.table.mira), key=lambda character: character.pk
        )
        party = Party.objects.create(name="The other table", owner=self.table.player)
        for character in (self.high, self.low):
            PartyMembership.objects.create(party=party, character=character)
            Character.objects.filter(pk=character.pk).update(
                fatigue_damage=character.pools()[0] * 2
            )
        return services.create_expedition(
            self.table.game_master, "Another outing", party
        )

    def accept_all_saves(self, expedition: Expedition) -> Callable[[], Any]:
        """Accept all, as a page of the expedition now drawn would press it,
        with every save made."""
        drawn = due.bench_drawn(expedition, self.table.game_master).saves
        assert drawn is not None
        self.assertEqual(len(drawn.rolls), 2)
        rolls = [
            due.RollShown(roll.key, 3, roll.mark, roll.sends[due.ASKED])
            for roll in drawn.rolls
        ]
        return lambda: due.accept_all_saves(
            expedition.pk, self.table.game_master, rolls
        )

    def test_two_expeditions_that_share_two_characters_do_not_deadlock(self) -> None:
        """One undoes the newest save of its set while the other accepts its
        own: they meet on the character both take first. Had the undo locked
        that save's character alone, it would hold the one the other wants
        next."""
        other = self.both_dying_in_another_expedition()
        first_set = self.accept_all_saves(self.table.fresh())()
        begin_next_turn(other.pk, self.table.game_master, 0)
        accept = self.accept_all_saves(Expedition.objects.get(pk=other.pk))
        undone = self.while_held(
            lambda: character_services.lock_characters([self.low.pk]),
            lambda: undo.undo(
                self.table.expedition.pk, self.table.game_master, first_set[-1].sequence
            ),
            then=accept,
        )
        # The other's saves are the newer, so the undo finds the record changed.
        self.assertIsInstance(undone, services.ExpeditionRefusal)
        self.assertEqual(str(undone), words().refusals.undo_changed_since)
        self.assertEqual(other.events.filter(kind=KIND_SURVIVAL_SAVE).count(), 2)

    def test_a_change_to_several_characters_takes_the_lowest_first(self) -> None:
        """Each of these writes to the higher key first. While it waits for
        the lower, the higher is still free."""
        other = self.both_dying_in_another_expedition()
        accept = self.accept_all_saves(other)

        def open_their_fights() -> None:
            for character in (self.high, self.low):
                Seat.objects.create(
                    expedition=other,
                    member=character,
                    started_pools={STARTED_FATIGUE: 1, STARTED_BODY: 1},
                )

        def write_back() -> None:
            with transaction.atomic():
                _write_back(
                    [
                        character_services.FightReport(
                            character_id=character.pk,
                            fight="a fight",
                            turn=1,
                            body_lost=1,
                        )
                        for character in (self.high, self.low)
                    ]
                )

        for name, prepare, change in (
            ("accept all", lambda: None, accept),
            (
                "end",
                open_their_fights,
                lambda: services.end_expedition(other.pk, self.table.game_master),
            ),
            ("a battle's turn", lambda: None, write_back),
        ):
            with self.subTest(change=name):
                prepare()
                ended = self.while_held(
                    lambda: character_services.lock_characters([self.low.pk]),
                    change,
                    then=lambda: Character.objects.select_for_update(nowait=True).get(
                        pk=self.high.pk
                    ),
                )
                self.assertNotIsInstance(ended, Exception)

    def test_two_starts_at_once_put_a_character_in_play_once(self) -> None:
        kael = self.table.kael
        Character.objects.filter(pk=kael.pk).update(entered_play_at=None)
        session = GMSession.objects.create(user=kael.user, name="Two turns at once")
        session.characters.add(kael)
        first: list[tuple[int, Any]] = []

        def start() -> int:
            return character_services.record_entry_into_play(session_id=session.pk)

        def start_first() -> None:
            counted = start()
            first.append((counted, Character.objects.get(pk=kael.pk).entered_play_at))

        second = self.while_held(start_first, start)
        ((counted, entered),) = first
        self.assertEqual((counted, second), (1, 0))
        self.assertIsNotNone(entered)
        self.assertEqual(Character.objects.get(pk=kael.pk).entered_play_at, entered)

    def kael_s_save(self) -> due.RollView:
        """Kael dying, and the save a page then shows."""
        kael = self.table.kael
        assert kael.fatigue is not None
        Character.objects.filter(pk=kael.pk).update(fatigue_damage=kael.fatigue * 2)
        drawn = self.draw().saves
        assert drawn is not None
        (roll,) = drawn.rolls
        return roll

    def accept_save(self, roll: due.RollView, total: int, by: Any = None) -> Any:
        return due.accept_save(
            self.table.expedition.pk,
            by or self.table.game_master,
            due.RollShown(roll.key, total, roll.mark, roll.sends[due.ASKED]),
        )

    def save_on_the_sheet(self, *faces: int) -> Any:
        """The player's own press of the sheet's button."""
        return character_services.roll_survival_save(
            self.table.kael.pk,
            actor=self.table.kael.user,
            roller=FacesRoller(*faces),
        )

    def assert_kael_lives_with(self, lines: int) -> None:
        self.assertTrue(Character.objects.get(pk=self.table.kael.pk).is_alive)
        self.assertEqual(
            self.table.expedition.events.filter(kind=KIND_SURVIVAL_SAVE).count(), lines
        )

    def test_a_save_two_game_masters_accept_kills_or_spares_once(self) -> None:
        roll = self.kael_s_save()
        another = self.table.create_dm(username="another-gm")
        refused = self.while_held(
            lambda: self.accept_save(roll, 3),
            lambda: self.accept_save(roll, 18, another),
        )
        self.assertIsInstance(refused, MovedOn)
        self.assert_kael_lives_with(1)

    def test_a_save_accepted_while_the_sheet_makes_one_is_refused(self) -> None:
        roll = self.kael_s_save()
        refused = self.while_held(
            lambda: self.save_on_the_sheet(1, 1, 1), lambda: self.accept_save(roll, 18)
        )
        self.assertIsInstance(refused, MovedOn)
        self.assert_kael_lives_with(0)

    def test_the_sheet_s_save_while_one_is_accepted_is_refused(self) -> None:
        roll = self.kael_s_save()
        refused = self.while_held(
            lambda: self.accept_save(roll, 3), lambda: self.save_on_the_sheet(6, 6, 6)
        )
        self.assertIsInstance(refused, character_services.CharacterChangeError)
        self.assertEqual(
            str(refused), character_services.survival_save_already_rolled()
        )
        self.assert_kael_lives_with(1)
