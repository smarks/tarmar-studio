"""The rolls the dashboard asks for, thrown before they are accepted
(tarmar-studio #561).

A turn's initiative is owed. These tests hold a proposal to being thrown once
and read by every tab, to locking nothing, and to going with the roll it was
thrown for; Roll to what its page showed; and a page being drawn to writing
only what it must. What each set of rolls is, and Accept, are
test_due_initiative.py's and test_due_saves.py's; an action's dice are
test_action_due.py's.
"""

import random
import re
from dataclasses import replace
from unittest import mock

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings

from characters.models import Character
from characters.tests.test_locking import record_locked_fetches
from common.middleware import PINNED_DICE_HEADER
from common.rolling import RollRecord
from common.tests.test_pinned_dice_middleware import PINNED_DICE_MIDDLEWARE
from expeditions import due, services, workbench
from expeditions.models import Expedition, RollDue
from expeditions.panels import TURN_PANELS
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .test_due_initiative import InitiativeDueTestCase
from .test_resolve import Named

#: The faces the throws of a set show, and the one after them.
FACES, SECOND = (2, 5, 3), 6
#: A key no roll has.
NO_KEY = "0" * 64


class EnsureTest(InitiativeDueTestCase):
    def test_the_site_s_own_dice_throw_when_no_roller_is_given(self):
        with mock.patch.object(random, "randint", return_value=FACES[0]):
            rows = due.ensure(self.fresh(), self.game_master)
        self.assertEqual([row.faces for row in rows], [[FACES[0]]] * 3)

    def test_two_requests_that_race_read_the_one_written_first(self):
        """The other request writes its rows after this one has looked and
        found none, which the lock prevents only on PostgreSQL."""
        case = self

        class Raced(Named):
            def roll(self, specification: str, **asked) -> RollRecord:
                if not RollDue.objects.exists():
                    case.throw(*FACES)
                return super().roll(specification, **asked)

        rows = due.ensure(
            self.fresh(), self.game_master, roller=Raced(*[(SECOND,)] * 3)
        )
        self.assertEqual(rows[0].faces, [FACES[0]])
        self.assertEqual(RollDue.objects.count(), 3)

    def test_nothing_is_due_once_the_expedition_has_ended(self):
        self.throw(*FACES)
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(self.throw(), {})
        self.assertFalse(RollDue.objects.exists())

    def test_a_player_is_refused(self):
        with self.assertRaises(PermissionDenied):
            due.ensure(self.fresh(), self.player)
        self.assertFalse(RollDue.objects.exists())


class RerollTest(InitiativeDueTestCase):
    def reroll(self, row: RollDue, face: int) -> RollDue:
        return due.reroll(
            self.expedition.pk,
            self.game_master,
            row.key,
            due.proposal_mark(row),
            roller=Named((face,)),
        )

    def test_it_throws_again_and_counts_with_no_line(self):
        row = self.throw(*FACES)[self.kael_ref]
        kinds = self.kinds()
        again = self.reroll(row, SECOND)
        self.assertEqual((again.pk, again.key), (row.pk, row.key))
        self.assertEqual((again.faces, again.times_rolled), ([SECOND], 2))
        self.assertEqual(self.throw()[self.kael_ref].faces, [SECOND])
        self.assertEqual(self.kinds(), kinds)

    def test_a_page_out_of_step_is_refused_and_its_panels_drawn_again(self):
        row = self.throw(*FACES)[self.kael_ref]
        # The same face thrown again is a throw the page has not seen.
        self.reroll(row, FACES[0])
        with self.assertRaises(MovedOn) as refused:
            self.reroll(row, SECOND)
        self.assertEqual(str(refused.exception), words().roll.moved_on)
        self.assertEqual(refused.exception.panels, TURN_PANELS)
        self.assertEqual(self.throw()[self.kael_ref].faces, [FACES[0]])

    def test_a_roll_no_longer_due_is_refused(self):
        """Though its row is still there: nothing has drawn the page since."""
        row = self.throw(*FACES)[self.wolf_ref]
        self.fell_the_wolf()
        with self.assertRaises(MovedOn):
            self.reroll(row, SECOND)
        row.refresh_from_db()
        self.assertEqual(row.faces, [FACES[2]])

    def test_a_page_that_says_nothing_of_what_it_showed_is_refused(self):
        row = self.throw(*FACES)[self.kael_ref]
        with self.assertRaises(ExpeditionRefusal) as refused:
            due.reroll(self.expedition.pk, self.game_master, row.key, None)
        self.assertEqual(str(refused.exception), words().refusals.nothing_seen)

    def test_an_unknown_key_is_refused(self):
        mark = due.proposal_mark(self.throw(*FACES)[self.kael_ref])
        for key in (NO_KEY, None, 7):
            for seen in (mark, ""):
                with self.subTest(key=key, seen=seen), self.assertRaises(MovedOn):
                    due.reroll(self.expedition.pk, self.game_master, key, seen)


class DrawnTest(InitiativeDueTestCase):
    """The workbench read, and the rolls owed thrown, as a page is drawn."""

    def drawn(self) -> list[due.RollView]:
        """The rolls for initiative on a page just drawn."""
        shown = due.bench_drawn(self.fresh(), self.game_master).initiative
        return [] if shown is None else list(shown.rolls)

    def fell_mira(self) -> None:
        """Mira down: her roll is owed no longer, and the others' still are."""
        fatigue, _body = self.mira.pools()
        Character.objects.filter(pk=self.mira.pk).update(fatigue_damage=fatigue)

    def test_a_page_with_nothing_to_write_reads_once_and_takes_no_lock(self):
        """Drawn first with rolls to throw, which takes the expedition's row
        and reads the workbench again under it; then with them thrown."""
        self.login_as(self.game_master)
        for thrown, readings, locks in ((False, 2, True), (True, 1, False)):
            with (
                self.subTest(thrown=thrown),
                mock.patch.object(
                    workbench, "reading", side_effect=workbench.reading
                ) as read,
                record_locked_fetches() as locked,
            ):
                self.assertEqual(
                    self.client.get(self.url("dashboard")).status_code, 200
                )
                self.assertEqual(read.call_count, readings)
                self.assertEqual(
                    [model for model, _depth in locked],
                    [Expedition] * len(locked),
                )
                self.assertEqual(bool(locked), locks)

    def test_a_roll_no_longer_due_takes_the_lock_to_be_deleted(self):
        rows = self.throw(*FACES)
        self.fell_mira()
        with record_locked_fetches() as locked:
            self.assertEqual(len(self.drawn()), 2)
        self.assertTrue(locked)
        self.assertFalse(RollDue.objects.filter(pk=rows[self.mira_ref].pk).exists())

    def test_a_roll_taken_as_the_page_is_read_is_not_thrown_again(self):
        """The page reads the workbench, then another tab accepts Kael's roll
        and Mira falls: with the row held the page reads again, and shows
        the one still owed."""
        self.throw(*FACES)
        kael = self.shown()[self.kael_ref]
        first_reading = workbench.reading
        overtaken = []

        def read_then_overtaken(*given, **asked):
            read = first_reading(*given, **asked)
            if not overtaken:
                overtaken.append(True)
                self.accept(kael)
                self.fell_mira()
            return read

        with mock.patch.object(workbench, "reading", side_effect=read_then_overtaken):
            (roll,) = self.drawn()
        self.assertEqual(roll.key, RollDue.objects.get().key)
        self.assertEqual((roll.row, roll.value), (self.wolf_ref, FACES[2]))
        self.assertEqual(self.faces(), {self.kael_ref: FACES[0]})

    def test_an_expedition_that_ends_as_the_page_is_read_causes_no_write(self):
        """The wolf fallen leaves a roll to delete, so the page goes for the
        lock; the expedition ends before the page holds it."""
        kept = list(self.throw(*FACES).values())
        self.fell_the_wolf()
        first_reading = workbench.reading
        ended = []

        def read_then_ended(*given, **asked):
            read = first_reading(*given, **asked)
            if not ended:
                ended.append(True)
                services.end_expedition(self.expedition.pk, self.game_master)
            return read

        with (
            mock.patch.object(workbench, "reading", side_effect=read_then_ended),
            record_locked_fetches() as locked,
        ):
            self.assertEqual(self.drawn(), [])
        self.assertCountEqual(RollDue.objects.all(), kept)
        # Ending it takes the row and then everybody's records; the page takes
        # the row alone.
        models = [model for model, _depth in locked]
        self.assertEqual((models[0], models[-1]), (Expedition, Expedition))
        self.assertEqual(set(models[1:-1]), {Character})


class DescribedTest(SimpleTestCase):
    def test_every_control_is_described_by_what_is_on_the_page(self):
        """The verdict and the number needed, the field and its buttons alike;
        and by no line that is not drawn. The roll as a whole is described by
        its verdict alone."""
        roll = due.RollView(
            key=NO_KEY,
            label="a roll",
            value=9,
            adds="adds",
            needs="needs",
            bands=(workbench.Band(3, 18, "says"),),
            why_not="cannot show",
            mark="1,9",
            thrown_at="/roll/",
            accepted_at="/accept/",
            sends={},
            row="member-1",
            name="Kael",
            dice="3d6",
            minimum=3,
            maximum=18,
        )
        for shown, lines in (
            (roll, ["at-verdict", "at-needs"]),
            (replace(roll, needs=""), ["at-verdict", "at-needs"]),
            (replace(roll, adds=""), ["at-verdict", "at-needs"]),
            (replace(roll, needs="", adds=""), ["at-verdict"]),
        ):
            with self.subTest(terms=shown.terms):
                markup = render_to_string(
                    "expeditions/_roll.html",
                    {"roll": shown, "roll_id": "at", "roll_words": words().roll},
                )
                described = [
                    one.split()
                    for one in re.findall(r'aria-describedby="([^"]*)"', markup)
                ]
                self.assertEqual(described, [["at-verdict"], *[lines] * 3])
                for line in lines:
                    self.assertEqual(markup.count(f'id="{line}"'), 1)
                self.assertEqual('id="at-needs"' in markup, "at-needs" in lines)


@override_settings(
    DEBUG=True,
    E2E_DICE_SEEDING=True,
    MIDDLEWARE=[*settings.MIDDLEWARE, PINNED_DICE_MIDDLEWARE],
)
class PinnedOnAGetTest(InitiativeDueTestCase):
    def test_a_seed_on_the_page_s_own_get_fixes_the_rolls_it_makes(self):
        """The workbench is read while the template is drawn, after the view
        has returned: the browser tests' pin must still hold there."""
        self.login_as(self.game_master)
        for seed in (3, 4):
            RollDue.objects.all().delete()
            with self.subTest(seed=seed):
                response = self.client.get(
                    self.url("dashboard"), headers={PINNED_DICE_HEADER: str(seed)}
                )
                self.assertEqual(response.status_code, 200)
                dice = random.Random(seed)
                self.assertEqual(
                    [row.faces for row in self.throw().values()],
                    [[dice.randint(1, 6)] for _fighter in range(3)],
                )
