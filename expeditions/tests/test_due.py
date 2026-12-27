"""The rolls the dashboard asks for, thrown before they are accepted
(tarmar-studio #561).

The wolf's attack on Kael is due on the workbench. These tests hold the
proposal to being thrown once and read by every tab, to locking nothing, and
to changing with the roll and nothing else; Roll and Accept to what their
page showed; and the bands to the engine's own numbers.
"""

import json
import random
import re
from dataclasses import replace
from unittest import mock

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.template.loader import render_to_string
from django.test import override_settings

from battle.models import Battle
from characters.models import Character
from characters.tests.test_locking import record_locked_fetches
from common.middleware import PINNED_DICE_HEADER
from common.rolling import RollRecord
from common.signed_numbers import signed
from common.tests.test_pinned_dice_middleware import PINNED_DICE_MIDDLEWARE
from expeditions import damage_set, due, services, workbench
from expeditions.combat import ATTACKER_ID, Exchange, start_over, stated_mark
from expeditions.dice import HeldDie
from expeditions.models import (
    KIND_ACTION,
    Expedition,
    ExpeditionEvent,
    Pairing,
    RollDue,
    Seat,
)
from expeditions.panels import TURN_PANELS
from expeditions.resolve import ROLL_AGAIN, ROLL_STATED, ROLLS
from expeditions.seating import DEFENDING, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import LiveBoard, bench_as_shown, with_fixed_wording
from .test_held_dice import HeldDiceTestCase
from .test_resolve import Named

#: The faces the first throw shows, and the one after it.
FIRST, SECOND = 7, 15
#: One die of the wolf's bite.
DAMAGE_FACE = 3
#: A key no roll has.
NO_KEY = "0" * 64


class DueTestCase(HeldDiceTestCase):
    """The wolf's attack on Kael chosen, its d20 due, and the turn's
    initiative in, so that the workbench's roll is the only one due
    (:mod:`expeditions.tests.test_due_initiative` holds the others)."""

    def setUp(self) -> None:
        super().setUp()
        self.roll_initiative_as_shown()
        self.letter = self.chosen()

    def next_turn(self) -> ExpeditionEvent:
        """Begin the next turn, and roll the initiative it asks for."""
        begun = super().next_turn()
        self.roll_initiative_as_shown()
        return begun

    def fresh(self) -> Expedition:
        return Expedition.objects.get(pk=self.expedition.pk)

    def ensure(self, *faces: int) -> tuple[RollDue, ...]:
        """The rolls due, thrown as named. Any throw not named fails."""
        roller = Named(*((face,) for face in faces))
        rows = due.ensure(self.fresh(), self.game_master, roller=roller)
        self.assertEqual(roller.waiting, [], "a face named was not thrown")
        return rows

    def proposal(self, *faces: int) -> RollDue:
        (row,) = self.ensure(*faces)
        return row

    def exchange(self) -> Exchange:
        exchange = self.read().exchange
        assert exchange is not None
        return exchange

    def change(self, **given: object) -> workbench.WorkbenchReading:
        """Change one control, the form sending the rest as they stand."""
        read = self.read()
        shown = {
            workbench.ACTOR: read.actor,
            workbench.TARGET: read.target,
            workbench.LETTER: read.letter,
            workbench.RESPONSE: read.response,
        }
        return self.choose(**{**shown, **given})

    def take(self, row: RollDue, total: object) -> HeldDie:
        return due.take(
            self.expedition.pk,
            self.game_master,
            row.key,
            total,
            due.proposal_mark(row),
        )

    def reroll(self, row: RollDue, face: int) -> RollDue:
        return due.reroll(
            self.expedition.pk,
            self.game_master,
            row.key,
            due.proposal_mark(row),
            roller=Named((face,)),
        )


class EnsureTest(DueTestCase):
    def test_the_attack_die_is_thrown_once_and_read_again(self):
        row = self.proposal(FIRST)
        self.assertEqual((row.dice, row.faces, row.times_rolled), ("1d20", [FIRST], 1))
        again = self.proposal()
        self.assertEqual((again.pk, again.faces), (row.pk, [FIRST]))

    def test_the_site_s_own_dice_throw_when_no_roller_is_given(self):
        with mock.patch.object(random, "randint", return_value=FIRST):
            (row,) = due.ensure(self.fresh(), self.game_master)
        self.assertEqual(row.faces, [FIRST])

    def test_two_requests_that_race_read_the_one_written_first(self):
        """The other request writes its row after this one has looked and
        found none, which the lock prevents only on PostgreSQL."""
        case = self

        class Raced(Named):
            def roll(self, specification: str, **asked) -> RollRecord:
                case.proposal(FIRST)
                return super().roll(specification, **asked)

        (row,) = due.ensure(self.fresh(), self.game_master, roller=Raced((SECOND,)))
        self.assertEqual(row.faces, [FIRST])
        self.assertEqual(RollDue.objects.count(), 1)

    def test_it_writes_no_line_makes_nothing_and_locks_no_choice(self):
        kinds = self.kinds()
        self.proposal(FIRST)
        self.assertEqual(self.kinds(), kinds)
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())
        self.assertEqual(self.read().held, "")
        self.assertEqual(self.change(target=self.mira_ref).target, self.mira_ref)

    def test_modifier_and_response_keep_the_die_and_move_the_number(self):
        row = self.proposal(FIRST)
        faces = {self.exchange().face}
        for given in ({"modifier": "-3"}, {"response": DEFENDING}):
            with self.subTest(given=given):
                self.change(**given)
                kept = self.proposal()
                self.assertEqual((kept.pk, kept.faces), (row.pk, [FIRST]))
                faces.add(self.exchange().face)
        self.assertEqual(len(faces), 3)

    def test_the_arc_keeps_the_die_while_the_option_stands(self):
        """From the side round to the rear the engine offers the same blow."""
        self.change(arc="side")
        self.change(letter=self.the_attack(self.read()).letter)
        self.change(response=workbench.RESPONSE_NONE)
        row = self.proposal(FIRST)
        face = self.exchange().face
        self.change(arc="rear")
        kept = self.proposal()
        self.assertEqual((kept.pk, kept.faces), (row.pk, [FIRST]))
        self.assertNotEqual(self.exchange().face, face)

    def test_a_choice_changed_and_made_again_starts_the_count_afresh(self):
        """The count of Roll presses is of the roll accepted, not of every
        die thrown before it: it goes with the roll a choice changed drops."""
        row = self.reroll(self.proposal(FIRST), SECOND)
        self.assertEqual(row.times_rolled, 2)
        for name, dropped in (
            (workbench.LETTER, {"letter": ""}),
            (workbench.TARGET, {"target": self.mira_ref}),
            (workbench.ACTOR, {"actor": self.kael_ref}),
        ):
            with self.subTest(changed=name):
                self.change(**dropped)
                self.assertEqual(self.ensure(), ())
                self.assertFalse(RollDue.objects.exists())
                self.chosen()
                again = self.proposal(FIRST)
                self.assertEqual((again.key, again.times_rolled), (row.key, 1))
                self.reroll(again, SECOND)
        page, showing = bench_as_shown(self.fresh(), self.game_master)
        self.assertEqual(self.take(RollDue.objects.get(), showing).rolled_again, 1)
        self.assertEqual(page.key, row.key)

    def test_another_target_turn_or_actor_is_another_roll(self):
        rows = [self.proposal(FIRST)]
        self.change(target=self.mira_ref)
        letter = self.the_attack(self.read()).letter
        self.change(letter=letter)
        self.change(response=workbench.RESPONSE_NONE)
        rows.append(self.proposal(FIRST))
        self.next_turn()
        self.chosen()
        rows.append(self.proposal(FIRST))
        read = self.kael_at_the_wolf()
        self.change(letter=self.the_attack(read).letter)
        self.change(response=workbench.RESPONSE_NONE)
        rows.append(self.proposal(FIRST))
        self.assertEqual(len({row.key for row in rows}), len(rows))
        # Each was deleted as it stopped being due.
        self.assertEqual(list(RollDue.objects.all()), rows[-1:])

    def test_each_part_of_a_reading_named_in_the_key_changes_it(self):
        """Option, dice held and roll asked for, one at a time: at the table
        they move together."""

        def key_with(**changed: object) -> str:
            read = mock.Mock(
                turn=1,
                actor=self.wolf_ref,
                target=self.kael_ref,
                letter="a",
                dice_why_not="",
                asked_mark="1d20,attack",
            )
            read.exchange.stated_mark = changed.pop("stated_mark", "")
            read.configure_mock(**changed)
            with mock.patch.object(workbench, "reading", return_value=read):
                (die,) = due._dice_due(self.fresh(), self.game_master)
            return die.key

        same = key_with()
        self.assertEqual(key_with(), same)
        for changed in (
            {"turn": 2},
            {"actor": self.mira_ref},
            {"target": self.mira_ref},
            {"letter": "b"},
            {"asked_mark": "2d6,damage"},
            {"stated_mark": "14"},
        ):
            with self.subTest(changed=changed):
                self.assertNotEqual(key_with(**changed), same)
        for changed in ({"arc": "rear"}, {"range_hexes": 4}, {"modifier": 2}):
            with self.subTest(changed=changed):
                self.assertEqual(key_with(**changed), same)

    def test_a_die_held_makes_the_next_one_due(self):
        first = self.proposal(FIRST)
        self.state(self.hit())
        damage = self.proposal(3)
        owed = self.exchange().owed
        assert owed is not None
        self.assertEqual(damage.dice, owed.dice)
        self.assertNotEqual(damage.key, first.key)
        self.assertEqual(RollDue.objects.count(), 1)
        # Started over, the attack's d20 is a new throw.
        pairing = self.pairing()
        start_over(
            self.expedition.pk,
            self.game_master,
            pairing.pk,
            stated_mark(pairing.stated),
        )
        self.chosen()
        self.assertEqual(self.proposal(SECOND).faces, [SECOND])

    def test_nothing_is_due_with_a_choice_missing(self):
        self.proposal(FIRST)
        self.change(letter="")
        self.assertEqual(self.ensure(), ())
        self.assertFalse(RollDue.objects.exists())

    def test_nothing_is_due_once_the_expedition_has_ended(self):
        self.proposal(FIRST)
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(self.ensure(), ())
        self.assertFalse(RollDue.objects.exists())

    def test_another_game_master_s_roll_is_left_alone(self):
        mine = self.proposal(FIRST)
        other = self.create_dm(username="second-gm")
        self.assertEqual(due.ensure(self.fresh(), other), ())
        self.assertEqual(self.proposal().pk, mine.pk)
        # With the same choices made, they are shown the same roll.
        for given in (
            {"actor": self.wolf_ref},
            {"target": self.kael_ref},
            {"letter": self.letter},
            {"response": workbench.RESPONSE_NONE},
        ):
            mark = workbench.reading(self.fresh(), other).mark
            workbench.choose(self.expedition.pk, other, mark, given)
        (theirs,) = due.ensure(self.fresh(), other, roller=Named())
        self.assertEqual((theirs.pk, theirs.faces), (mine.pk, [FIRST]))

    def test_a_player_is_refused(self):
        with self.assertRaises(PermissionDenied):
            due.ensure(self.fresh(), self.player)
        self.assertFalse(RollDue.objects.exists())


class RerollTest(DueTestCase):
    def test_it_throws_again_and_counts_with_no_line(self):
        row = self.proposal(FIRST)
        kinds = self.kinds()
        again = self.reroll(row, SECOND)
        self.assertEqual((again.pk, again.key), (row.pk, row.key))
        self.assertEqual((again.faces, again.times_rolled), ([SECOND], 2))
        self.assertEqual(self.proposal().faces, [SECOND])
        self.assertEqual(self.kinds(), kinds)

    def test_a_page_out_of_step_is_refused_and_its_panels_drawn_again(self):
        row = self.proposal(FIRST)
        # The same face thrown again is a throw the page has not seen.
        self.reroll(row, FIRST)
        with self.assertRaises(MovedOn) as refused:
            self.reroll(row, SECOND)
        self.assertEqual(str(refused.exception), words().roll.moved_on)
        self.assertEqual(refused.exception.panels, TURN_PANELS)
        self.assertEqual(self.proposal().faces, [FIRST])

    def test_a_roll_no_longer_due_is_refused(self):
        """Though its row is still there: nothing has drawn the page since."""
        row = self.proposal(FIRST)
        self.change(target=self.mira_ref)
        with self.assertRaises(MovedOn):
            self.reroll(row, SECOND)
        row.refresh_from_db()
        self.assertEqual(row.faces, [FIRST])

    def test_a_page_that_says_nothing_of_what_it_showed_is_refused(self):
        row = self.proposal(FIRST)
        with self.assertRaises(ExpeditionRefusal) as refused:
            due.reroll(self.expedition.pk, self.game_master, row.key, None)
        self.assertEqual(str(refused.exception), words().refusals.nothing_seen)

    def test_an_unknown_key_is_refused(self):
        mark = due.proposal_mark(self.proposal(FIRST))
        for key in (NO_KEY, None, 7):
            for seen in (mark, ""):
                with self.subTest(key=key, seen=seen), self.assertRaises(MovedOn):
                    due.reroll(self.expedition.pk, self.game_master, key, seen)


class TakeTest(DueTestCase):
    def test_the_total_showing_is_the_site_s_roll_with_its_faces(self):
        row = self.reroll(self.proposal(FIRST), SECOND)
        self.assertEqual(
            self.take(row, SECOND),
            HeldDie(SECOND, (SECOND,), rolled_again=1),
        )

    def test_another_total_was_thrown_at_the_table(self):
        taken = self.take(self.proposal(FIRST), SECOND)
        self.assertEqual(taken, HeldDie(SECOND))
        self.assertFalse(taken.rolled_here)

    def test_a_roll_is_taken_once(self):
        row = self.proposal(FIRST)
        self.take(row, FIRST)
        with self.assertRaises(MovedOn):
            self.take(row, FIRST)
        self.assertEqual(self.proposal(SECOND).faces, [SECOND])

    def test_a_total_the_dice_cannot_show_is_refused_and_the_roll_kept(self):
        row = self.proposal(FIRST)
        for total in (0, 21, -1):
            with self.subTest(total=total), self.assertRaises(ExpeditionRefusal):
                self.take(row, total)
        for total in (None, "7", 7.0, True):
            with (
                self.subTest(total=total),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.take(row, total)
            self.assertEqual(
                str(refused.exception), words().refusals.stated_not_a_number
            )
        self.assertEqual(self.proposal().pk, row.pk)

    def test_a_page_out_of_step_is_refused(self):
        row = self.proposal(FIRST)
        self.reroll(row, SECOND)
        with self.assertRaises(MovedOn):
            self.take(row, FIRST)
        self.assertEqual(self.proposal().faces, [SECOND])


@with_fixed_wording
class BandsTest(DueTestCase):
    def bands(self) -> list[tuple[int, int, str]]:
        return [
            (band.lowest, band.highest, band.words)
            for band in workbench.verdict_bands(self.read())
        ]

    def expected(self) -> list[tuple[int, int, str]]:
        """The bands about the face the engine's forecast says hits."""
        face = self.hit()
        said = words().roll
        return [
            (1, 1, said.fumble),
            (2, face - 1, said.miss),
            (face, 19, said.hit),
            (20, 20, said.critical),
        ]

    def test_the_bands_turn_at_the_number_needed_and_move_with_it(self):
        faces = set()
        for given in (
            {},
            {"response": DEFENDING},
            {"modifier": "2"},
        ):
            with self.subTest(given=given):
                if given:
                    self.change(**given)
                self.assertEqual(self.bands(), self.expected())
                faces.add(self.hit())
        self.assertGreater(len(faces), 1)

    def test_reading_them_writes_nothing(self):
        kinds = self.kinds()
        self.bands()
        self.assertEqual(self.kinds(), kinds)
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())

    def test_a_confirming_roll_and_a_fumble_are_said_as_the_engine_says_them(self):
        """The confirming roll turns at the number that hits, and wins above
        it; each face of a fumble names what it does."""
        face = self.hit()
        self.state(20)
        confirm = workbench.verdict_bands(self.read())
        self.assertEqual(
            [(band.lowest, band.highest, band.wins) for band in confirm],
            [(1, face - 1, False), (face, 20, True)],
        )
        self.start_over()
        self.chosen()
        self.state(1)
        owed = self.exchange().owed
        assert owed is not None
        fumble = workbench.verdict_bands(self.read())
        self.assertEqual(
            (fumble[0].lowest, fumble[-1].highest), (owed.minimum, owed.maximum)
        )
        self.assertGreater(len(fumble), 1)
        self.assertFalse(any(band.wins for band in fumble))
        # What the page says of a face is what the log then says.
        last = fumble[-1]
        self.state(last.highest)
        event = workbench.resolve_chosen(
            self.expedition.pk, self.game_master, *self.shown()
        )
        self.assertTrue(
            any(last.words.lower() in line.lower() for line in event.lines), event.lines
        )

    def test_damage_is_said_as_what_it_comes_to(self):
        self.state(self.hit())
        owed = self.exchange().owed
        assert owed is not None
        self.assertEqual(
            self.bands(),
            [
                (
                    total,
                    total,
                    words().roll.comes_to.format(
                        total=total + owed.modifier, purpose=owed.purpose
                    ),
                )
                for total in range(owed.minimum, owed.maximum + 1)
            ],
        )

    def test_no_die_to_take_has_none(self):
        self.change(letter="")
        self.assertEqual(self.bands(), [])


@with_fixed_wording
class AQuickArcherTest(DueTestCase):
    """Kael, quick enough to loose twice, shoots the wolf six hexes off."""

    def chosen(self, response: str = workbench.RESPONSE_NONE) -> str:
        kael = Character.objects.filter(pk=self.kael.pk)
        kael.update(equipment=[{"item_id": "longbow", "quantity": 1}])
        bow = seated(self.seat(member=kael.get()), ATTACKER_ID).weapon
        assert bow.double_shot_dex, "the canon's longbow has a second shot"
        kael.update(dexterity=bow.double_shot_dex + 2)
        self.kael_at_the_wolf()
        self.change(range="6")
        letter = self.the_attack(self.read()).letter
        self.change(letter=letter)
        self.change(response=response)
        return letter

    def test_the_range_keeps_the_die(self):
        row = self.proposal(FIRST)
        face = self.exchange().face
        self.change(range="20")
        kept = self.proposal()
        self.assertEqual((kept.pk, kept.faces), (row.pk, [FIRST]))
        self.assertNotEqual(self.exchange().face, face)

    def test_the_second_shot_is_another_roll_with_bands_of_its_own(self):
        first = self.proposal(FIRST)
        bands = workbench.verdict_bands(self.read())
        self.assertEqual(len(bands), 4)
        self.state(2)
        second = self.proposal(FIRST)
        self.assertEqual(second.dice, first.dice)
        self.assertNotEqual(second.key, first.key)
        self.assertEqual(workbench.verdict_bands(self.read()), bands)


class DrawnTest(LiveBoard, DueTestCase):
    """The workbench read, and its roll thrown, as a page is drawn."""

    def drawn(self, viewer=None) -> due.BenchDrawn:
        return due.bench_drawn(self.fresh(), viewer or self.game_master)

    def test_a_roll_is_drawn_from_its_proposal_and_what_the_dice_do(self):
        face = self.hit()
        row = self.proposal(FIRST)
        roll = self.drawn().roll
        assert roll is not None
        said = words().roll
        self.assertEqual(
            (roll.key, roll.value, roll.minimum, roll.maximum, roll.mark),
            (row.key, FIRST, 1, 20, due.proposal_mark(row)),
        )
        self.assertEqual(roll.needs, said.needs.format(lowest=face))
        # What is added is in the number needed already, and says so.
        owed = self.exchange().owed
        assert owed is not None and owed.modifier
        self.assertIn(said.counted.format(modifier=signed(owed.modifier)), roll.adds)
        self.assertEqual(roll.verdict, said.hit if face <= FIRST else said.miss)
        self.assertEqual(
            json.loads(roll.bands_json),
            [
                [band.lowest, band.highest, band.words, False]
                for band in workbench.verdict_bands(self.read())
            ],
        )
        self.assertEqual(
            roll.sends, dict(zip((due.SEEN, due.HELD, due.ASKED), self.shown()))
        )

    def test_damage_needs_nothing_and_says_what_is_added(self):
        self.state(self.hit())
        roll = self.drawn().roll
        owed = self.exchange().owed
        assert roll is not None and owed is not None
        self.assertEqual(roll.needs, "")
        self.assertIn(
            words().roll.adds.format(modifier=signed(owed.modifier)), roll.adds
        )

    def test_a_page_with_nothing_to_write_reads_once_and_takes_no_lock(self):
        """Drawn first with a roll to throw, which takes the expedition's row
        and reads the workbench again under it; then with it thrown."""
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
        self.proposal(FIRST)
        self.change(letter="")
        with record_locked_fetches() as locked:
            self.assertIsNone(self.drawn().roll)
        self.assertTrue(locked)
        self.assertFalse(RollDue.objects.exists())

    def test_a_roll_taken_as_the_page_is_read_is_not_thrown_again(self):
        """The page reads the workbench, then another tab accepts its roll:
        with the row held the page reads again, and shows the next."""
        page, showing = bench_as_shown(
            self.fresh(), self.game_master, Named((self.hit(),))
        )
        first_reading = workbench.reading
        accepted = []

        def read_then_overtaken(*given, **asked):
            read = first_reading(*given, **asked)
            if not accepted:
                accepted.append(page.key)
                due.accept(self.expedition.pk, self.game_master, page, showing)
            return read

        with mock.patch.object(workbench, "reading", side_effect=read_then_overtaken):
            roll = self.drawn().roll
        row = RollDue.objects.get()
        assert roll is not None
        self.assertNotEqual(row.key, page.key)
        self.assertEqual((roll.key, roll.value), (row.key, sum(row.faces)))
        self.assertEqual(Pairing.objects.get().stated, [showing])

    def test_every_control_is_described_by_what_is_on_the_page(self):
        """The verdict and the number needed, the field and its three
        buttons alike; and by no line that is not drawn. The roll as a whole,
        where the keyboard comes when it takes another's place, is described
        by its verdict alone."""
        self.proposal(FIRST)
        roll = self.drawn().roll
        assert roll is not None
        self.assertNotEqual(roll.terms, "")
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
                described = re.findall(r'aria-describedby="([^"]*)"', markup)
                self.assertEqual(
                    [one.split() for one in described],
                    [["at-verdict"], *[lines] * 4],
                )
                for line in lines:
                    self.assertEqual(markup.count(f'id="{line}"'), 1)
                self.assertEqual('id="at-needs"' in markup, "at-needs" in lines)

    def test_who_may_not_change_the_expedition_causes_no_write(self):
        self.assertIsNone(self.drawn(self.player).roll)
        self.assertFalse(RollDue.objects.exists())

    def test_an_expedition_that_has_ended_causes_no_write(self):
        self.proposal(FIRST)
        services.end_expedition(self.expedition.pk, self.game_master)
        kept = RollDue.objects.count()
        self.assertIsNone(self.drawn().roll)
        self.assertEqual(RollDue.objects.count(), kept)

    def test_nor_does_one_that_ends_as_the_page_is_read(self):
        """Another choice made leaves a roll to delete, so the page goes for
        the lock; the expedition ends before the page holds it."""
        kept = self.proposal(FIRST)
        self.change(letter="")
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
            self.assertIsNone(self.drawn().roll)
        self.assertEqual(list(RollDue.objects.all()), [kept])
        # Ending it takes the row and then everybody's records; the page takes
        # the row alone.
        self.assertEqual(
            [model for model, _depth in locked], [Expedition, Character, Expedition]
        )

    def test_a_battle_ended_since_the_page_read_it_costs_no_roll(self):
        """The page read the battles while one held Kael. It has ended, and
        another tab has thrown his attacker's roll and pressed Roll, before
        the page holds the expedition's row."""
        self.on_a_live_board(self.kael)
        fights = services.live_fights(self.fresh())
        held = workbench.reading(self.fresh(), self.game_master, fights=fights)
        self.assertNotEqual(held.dice_why_not, "")
        Battle.objects.update(status=Battle.STATUS_FINISHED)
        thrown = self.reroll(self.proposal(FIRST), SECOND)
        roll = due.bench_drawn(self.fresh(), self.game_master, fights=fights).roll
        self.assertEqual(
            list(RollDue.objects.values_list("pk", "times_rolled")), [(thrown.pk, 2)]
        )
        assert roll is not None
        self.assertEqual((roll.key, roll.value), (thrown.key, SECOND))


class AcceptTest(DueTestCase):
    """The workbench's roll accepted, one die after another."""

    def page(self, *faces: int) -> tuple[due.BenchShown, int]:
        roller = Named(*((face,) for face in faces)) if faces else None
        return bench_as_shown(self.fresh(), self.game_master, roller)

    def accept(self, page: due.BenchShown, total: object):
        return due.accept(self.expedition.pk, self.game_master, page, total)

    def test_a_die_accepted_is_held_with_its_faces_and_the_next_falls_due(self):
        hit = self.hit()
        page, showing = self.page(hit)
        read = self.accept(page, showing)
        self.assertIsInstance(read, workbench.WorkbenchReading)
        stored = Pairing.objects.get()
        self.assertEqual(
            (stored.stated, stored.held_faces, stored.held_rolled_again),
            ([hit], [[hit]], [0]),
        )
        self.assertFalse(self.expedition.events.filter(kind=KIND_ACTION).exists())
        following, _showing = self.page()
        self.assertNotEqual(following.key, page.key)

    def test_accepting_the_last_die_writes_the_action(self):
        page, showing = self.page(self.hit() - 1)
        event = self.accept(page, showing)
        self.assertIsInstance(event, ExpeditionEvent)
        self.assertEqual(event.kind, KIND_ACTION)
        self.assertFalse(RollDue.objects.exists())
        self.assertFalse(Pairing.objects.get().stated)

    def test_a_refusal_leaves_the_roll_waiting(self):
        page, showing = self.page(FIRST)
        for name, wrong, total in (
            ("a number no d20 shows", page, 21),
            ("a draft moved on", replace(page, seen="another"), showing),
            ("another count of dice held", replace(page, held=1), showing),
            ("another roll asked for", replace(page, asked="1d6,fumble"), showing),
            ("another throw", replace(page, shown="2,7"), showing),
        ):
            for press in (due.accept, due.accept_all):
                with (
                    self.subTest(name, press=press.__name__),
                    self.assertRaises(ExpeditionRefusal),
                ):
                    press(self.expedition.pk, self.game_master, wrong, total)
                self.assertEqual(self.proposal().faces, [FIRST])
                self.assertFalse(Pairing.objects.exists())

    def test_accept_all_takes_the_number_typed_and_rolls_what_follows(self):
        hit = self.hit()
        page, _showing = self.page(1)
        event = due.accept_all(
            self.expedition.pk,
            self.game_master,
            page,
            hit,
            roller=Named((DAMAGE_FACE,)),
        )
        self.assertEqual(
            [(roll["faces"], roll[ROLL_STATED]) for roll in event.payload[ROLLS]],
            [([hit], True), ([DAMAGE_FACE], False)],
        )
        self.assertFalse(RollDue.objects.exists())

    def test_the_line_says_rolled_or_typed_and_how_often_roll_was_pressed(self):
        """More than none is said; none is not."""
        log = words().log
        miss = self.hit() - 1
        for presses, total, accepted in (
            (0, miss, log.rolled_faces.format(faces=miss, again="")),
            (
                1,
                miss,
                log.rolled_faces.format(faces=miss, again=log.rolled_again_once),
            ),
            (
                3,
                miss - 1,
                log.stated_faces.format(
                    total=miss - 1, again=log.rolled_again.format(times=3)
                ),
            ),
        ):
            with self.subTest(presses=presses):
                row = self.proposal(miss)
                for _press in range(presses):
                    row = self.reroll(row, miss)
                page, _showing = self.page()
                event = self.accept(page, total)
                self.assertTrue(
                    any(f"1d20: {accepted}" in line for line in event.lines),
                    event.lines,
                )
                self.assertEqual(
                    [roll[ROLL_AGAIN] for roll in event.payload[ROLLS]], [presses]
                )
                self.next_turn()
                self.chosen()

    def test_the_count_outlives_the_damage_being_set(self):
        hit = self.hit()
        row = self.reroll(self.proposal(hit), hit)
        page, showing = self.page()
        self.assertEqual(page.key, row.key)
        event = due.accept_all(
            self.expedition.pk,
            self.game_master,
            page,
            showing,
            roller=Named((DAMAGE_FACE,)),
        )
        kept = damage_set._kept(event.payload[ROLLS])  # noqa: SLF001
        self.assertEqual([roll.die.rolled_again for roll in kept], [1, 0])


@override_settings(
    DEBUG=True,
    E2E_DICE_SEEDING=True,
    MIDDLEWARE=[*settings.MIDDLEWARE, PINNED_DICE_MIDDLEWARE],
)
class PinnedOnAGetTest(DueTestCase):
    def test_a_seed_on_the_page_s_own_get_fixes_the_roll_it_makes(self):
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
                self.assertEqual(
                    RollDue.objects.get().faces, [random.Random(seed).randint(1, 20)]
                )
