"""One roll and two requests for it at once, each on a connection of its own
(tarmar-studio #561).

Two tabs accept the same roll, or one throws what is due while the other
accepts: the lock on the expedition's row puts them in turn. A page with
nothing to throw or delete takes no lock and waits for nobody. Only Postgres
takes that lock, so only Postgres can show either (issue #436).
"""

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from django.db import connection, transaction
from django.test import TransactionTestCase

from expeditions import combat, due, initiative, workbench
from expeditions.dice import HeldDie
from expeditions.models import KIND_INITIATIVE_ROLLED, Pairing, RollDue
from expeditions.services import MovedOn
from expeditions.wording import words

from .helpers import bench_as_shown
from .test_due import DueTestCase
from .test_resolve import Named

#: How long the second request is given to reach the lock, or to end once it
#: is let go. Passing it fails the test; nothing waits it out.
PATIENCE_SECONDS = 30
#: Backends of this database waiting for a lock another holds.
WAITING_FOR_A_LOCK = """
    SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'
"""


@pytest.mark.postgres
class TwoConnectionsTest(TransactionTestCase):
    """The wolf's attack on Kael chosen and its d20 due, committed where a
    second connection reads it. By hand, against a throwaway server, with the
    ``prod`` group::

        DATABASE_URL=postgres://user@127.0.0.1:5499/postgres \\
            uv run --group prod pytest -m postgres -n0 --no-cov
    """

    def setUp(self) -> None:
        self.assertEqual(connection.vendor, "postgresql", "run it on Postgres")
        # The table the other tests of a roll are set at. Their class rolls
        # its transaction back, which would hide it from the second
        # connection, so only what it sets up is borrowed.
        self.table = DueTestCase()
        self.addCleanup(self.table.doCleanups)
        self.table.setUp()

    def while_held(self, first: Callable[[], Any], second: Callable[[], Any]) -> Any:
        """Run ``first``, start ``second`` on another connection, and commit
        ``first`` once ``second`` is waiting for its lock.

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

    def page(self, face: int) -> tuple[due.BenchShown, int]:
        """The page both requests come from, its roll thrown as named."""
        return bench_as_shown(
            self.table.expedition, self.table.game_master, Named((face,))
        )

    def ensure(self) -> tuple[RollDue, ...]:
        return due.ensure(self.table.fresh(), self.table.game_master)

    def draw(self) -> due.BenchDrawn:
        return due.bench_drawn(self.table.fresh(), self.table.game_master)

    def accept(self, page: due.BenchShown, total: int) -> Any:
        return due.accept(self.table.expedition.pk, self.table.game_master, page, total)

    def test_a_roll_two_requests_take_is_taken_once(self) -> None:
        page, showing = self.page(self.table.hit())

        def take() -> HeldDie:
            return due.take(
                self.table.expedition.pk,
                self.table.game_master,
                page.key,
                showing,
                page.shown,
            )

        refused = self.while_held(take, take)
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(str(refused), words().roll.moved_on)
        self.assertFalse(RollDue.objects.exists())

    def test_a_roll_two_tabs_accept_is_held_once(self) -> None:
        page, showing = self.page(self.table.hit())
        refused = self.while_held(
            lambda: self.accept(page, showing), lambda: self.accept(page, showing)
        )
        self.assertIsInstance(refused, MovedOn)
        self.assertEqual(Pairing.objects.get().stated, [showing])

    def test_a_roll_ensured_while_it_is_taken_is_the_next(self) -> None:
        """What a page with something to write does under the lock: it does
        not throw the roll just taken a second time."""
        page, showing = self.page(self.table.hit())
        ensured = self.while_held(lambda: self.accept(page, showing), self.ensure)
        self.assertIsInstance(ensured, tuple)
        self.assertEqual(ensured, (RollDue.objects.get(),))
        self.assertNotEqual(ensured[0].key, page.key)

    def test_a_page_with_nothing_to_write_waits_for_no_lock(self) -> None:
        """Drawn while another tab accepts the roll, it shows the roll as it
        still stood. Pressed after, that roll is refused, and the page then
        drawn shows the next."""
        page, showing = self.page(self.table.hit())
        drawn: list[due.BenchDrawn] = []

        def draw() -> None:
            try:
                drawn.append(self.draw())
            finally:
                connection.close()

        other = threading.Thread(target=draw, daemon=True)
        with transaction.atomic():
            self.accept(page, showing)
            other.start()
            other.join(PATIENCE_SECONDS)
            self.assertFalse(other.is_alive(), "the page waited for the lock")
        (behind,) = drawn
        assert behind.roll is not None
        self.assertEqual((behind.roll.key, behind.roll.value), (page.key, showing))
        with self.assertRaises(MovedOn):
            self.accept(page, showing)
        after = self.draw()
        assert after.roll is not None
        self.assertEqual(after.roll.key, RollDue.objects.get().key)
        self.assertNotEqual(after.roll.key, page.key)

    def test_a_roll_taken_while_it_is_ensured_is_the_one_shown(self) -> None:
        """The roll is found and left, so what the other tab accepts still
        stands."""
        page, showing = self.page(self.table.hit())
        read = self.while_held(self.ensure, lambda: self.accept(page, showing))
        self.assertIsInstance(read, workbench.WorkbenchReading)
        self.assertEqual(Pairing.objects.get().stated, [showing])

    def test_two_pages_drawn_at_once_show_one_throw(self) -> None:
        RollDue.objects.all().delete()
        drawn: list[due.BenchDrawn] = []

        def draw() -> due.BenchDrawn:
            drawn.append(self.draw())
            return drawn[-1]

        second = self.while_held(draw, draw)
        self.assertEqual(second.roll, drawn[0].roll)
        self.assertEqual(RollDue.objects.count(), 1)

    def initiative_owed(self) -> list[due.RollShown]:
        """Next turn pressed: the rolls owed as a page then shows them."""
        combat.next_turn(self.table.expedition.pk, self.table.game_master, 0)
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
