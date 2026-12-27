"""The rolls the dashboard asks for, thrown before they are accepted
(tarmar-studio #561).

The wolf's attack on Kael is due on the workbench. These tests hold the
proposal to being thrown once and read by every tab, to locking nothing, and
to changing with the roll and nothing else; Roll and Accept to what their
page showed; and the bands to the engine's own numbers.
"""

import random
from unittest import mock

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.test import override_settings

from characters.models import Character
from common.middleware import PINNED_DICE_HEADER
from common.rolling import RollRecord
from common.tests.test_pinned_dice_middleware import PINNED_DICE_MIDDLEWARE
from expeditions import due, services, views, workbench
from expeditions.combat import ATTACKER_ID, Exchange, start_over, stated_mark
from expeditions.dice import HeldDie
from expeditions.models import Expedition, Pairing, RollDue, Seat
from expeditions.panels import ARRANGED_PANELS
from expeditions.seating import DEFENDING, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import with_fixed_wording
from .test_held_dice import HeldDiceTestCase
from .test_resolve import Named

#: The faces the first throw shows, and the one after it.
FIRST, SECOND = 7, 15
#: A key no roll has.
NO_KEY = "0" * 64


class DueTestCase(HeldDiceTestCase):
    """The wolf's attack on Kael chosen, its d20 due."""

    def setUp(self) -> None:
        super().setUp()
        self.letter = self.chosen()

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

    def take(self, row: RollDue, total: object) -> due.Taken:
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

    def test_a_page_out_of_step_is_refused_and_the_panel_drawn_again(self):
        row = self.proposal(FIRST)
        # The same face thrown again is a throw the page has not seen.
        self.reroll(row, FIRST)
        with self.assertRaises(MovedOn) as refused:
            self.reroll(row, SECOND)
        self.assertEqual(str(refused.exception), words().roll.moved_on)
        self.assertEqual(refused.exception.panels, ARRANGED_PANELS)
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
            due.Taken(die=HeldDie(SECOND, (SECOND,)), times_rolled=2),
        )

    def test_another_total_was_thrown_at_the_table(self):
        taken = self.take(self.proposal(FIRST), SECOND)
        self.assertEqual(taken.die, HeldDie(SECOND))
        self.assertFalse(taken.die.rolled_here)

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

    def test_a_die_that_is_no_attack_roll_has_none(self):
        """The confirming roll, a blow's damage, and no die at all."""
        for total in (20, self.hit()):
            with self.subTest(total=total):
                self.state(total)
                self.assertIsNotNone(self.exchange().owed)
                self.assertEqual(self.bands(), [])
                self.start_over()
                self.chosen()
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


@override_settings(
    DEBUG=True,
    E2E_DICE_SEEDING=True,
    MIDDLEWARE=[*settings.MIDDLEWARE, PINNED_DICE_MIDDLEWARE],
)
class PinnedOnAGetTest(DueTestCase):
    def test_a_seed_on_the_page_s_own_get_fixes_the_roll_it_makes(self):
        """The workbench is read while the template is drawn, after the view
        has returned: the browser tests' pin must still hold there."""
        read_as_before = views.workbench_reading

        def reading_after_ensuring(expedition, game_master, **asked):
            due.ensure(expedition, game_master)
            return read_as_before(expedition, game_master, **asked)

        self.login_as(self.game_master)
        for seed in (3, 4):
            RollDue.objects.all().delete()
            with (
                self.subTest(seed=seed),
                mock.patch.object(views, "workbench_reading", reading_after_ensuring),
            ):
                response = self.client.get(
                    self.url("dashboard"), headers={PINNED_DICE_HEADER: str(seed)}
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    RollDue.objects.get().faces, [random.Random(seed).randint(1, 20)]
                )
