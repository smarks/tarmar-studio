"""Dice as the adventure dashboard and its log name them: a hundred-sided die
is percentile dice, any other goes by its faces (tarmar-studio #549).

The rolls here are made up: which dice a canon's tables throw is the canon's,
and none may throw percentile dice, so nothing here waits for one that does.
"""

from dataclasses import replace

from django.test import SimpleTestCase
from django.utils.html import escape

from common.rolling import Roller, RollRecord
from encounters.generation import TERRAINS, generate_encounter
from expeditions import encounters
from expeditions.dice import dice_in_words
from expeditions.encounters import PAYLOAD_ROLLS
from expeditions.events import record_event
from expeditions.groups import GroupComposition, GroupMember, StatBlockPointer
from expeditions.models import KIND_DAYS, KIND_SURVIVAL_SAVE
from expeditions.person_tables import DIE, FACE, ROLLS
from expeditions.wording import words

from .helpers import ExpeditionTestCase, with_fixed_wording
from .test_person_tables import PersonTablesTestCase

PERCENTILE = "1d100"


def rolled(specification: str, *faces: int) -> RollRecord:
    """A roll of these dice that showed these faces."""
    return RollRecord(
        purpose="test",
        specification=specification,
        faces=faces,
        modifier=0,
        total=sum(faces),
        target_number=None,
        outcome=None,
    )


@with_fixed_wording
class DiceInWordsTest(SimpleTestCase):
    def test_one_hundred_sided_die_goes_by_its_name(self):
        for specification in (PERCENTILE, "d100", "1D100"):
            with self.subTest(specification=specification):
                self.assertEqual(dice_in_words(specification), words().dice.percentile)

    def test_any_other_dice_are_as_written(self):
        for specification in ("1d10", "d8", "3d6", "2d6+3", "2d100", "1d100+5"):
            with self.subTest(specification=specification):
                self.assertEqual(dice_in_words(specification), specification)

    def test_what_is_no_dice_is_refused(self):
        with self.assertRaises(ValueError):
            dice_in_words("a handful")


@with_fixed_wording
class LogLinesTest(SimpleTestCase):
    """Every line the log fills with dice names percentile dice so."""

    def test_an_encounter_s_tables_and_its_count(self):
        generated = generate_encounter(TERRAINS[0], roller=Roller(seed=1))
        tables = [
            rolled(PERCENTILE, 41 + place) for place in range(len(generated.steps))
        ]
        found = replace(generated, rolls=(*tables, rolled(PERCENTILE, 7)))
        said = words().log
        percentile = words().dice.percentile
        *table_lines, count_line = encounters.chain_lines(found)
        self.assertEqual(
            table_lines,
            [
                said.table_roll.format(
                    table=step.table.capitalize(),
                    dice=percentile,
                    roll=record.total,
                    entry=step.entry_name,
                )
                for step, record in zip(generated.steps, tables, strict=True)
            ],
        )
        self.assertEqual(
            count_line, said.count_roll.format(dice=percentile, faces="7", total=7)
        )

    def test_a_band_s_strength_and_each_head(self):
        guard = StatBlockPointer(written="guard", archetype="guard")
        band = GroupComposition(
            entry_name="Band",
            strength="Strong",
            members=(
                GroupMember(role="captain", fights_as=guard, is_leader=True),
                GroupMember(role="scout", fights_as=guard, is_leader=False),
            ),
            rolls=(rolled(PERCENTILE, 62), rolled(PERCENTILE, 9)),
        )
        said = words().log
        percentile = words().dice.percentile
        self.assertEqual(
            encounters.group_lines(band),
            [
                said.group_strength.format(
                    dice=percentile, roll=62, strength="Strong", leader="captain"
                ),
                said.group_member.format(dice=percentile, roll=9, role="scout"),
            ],
        )


class StoredLinesTest(ExpeditionTestCase):
    """A line is stored as it was written: one from before its words changed
    is drawn as it is, never rewritten."""

    def test_a_line_from_before_is_drawn_as_it_was_written(self):
        older_check = "Day 3, daytime check, 1d100: 41, no encounter"
        older_save = (
            "survival save, 3d6: [3, 3, 3] = 9 ≤ 12 (CON 12): survives this turn"
        )
        record_event(
            self.expedition,
            KIND_DAYS,
            actor=self.game_master,
            lines=[older_check],
            before=2,
            after=3,
        )
        record_event(
            self.expedition,
            KIND_SURVIVAL_SAVE,
            actor=self.game_master,
            name="Kael",
            note=older_save,
        )
        self.login_as(self.game_master)
        content = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(older_check, content)
        self.assertIn(older_save, content)


@with_fixed_wording
class PersonTablesTest(PersonTablesTestCase):
    """A person's tables: the log's line and the card, with what is stored
    left as the page writes it."""

    page_text = (
        "# Who They Are\n\n## Manner\n\n| d100 | Manner |\n| --- | --- |\n"
        "| 1-60 | Brisk |\n| 61-100 | Slow |\n"
    )

    def test_the_line_and_the_card_say_percentile_dice_and_the_record_does_not(self):
        event = self.roll()
        kept = self.kept()
        assert kept is not None
        (roll,) = kept[ROLLS]
        ((title, entry),) = roll["cells"]
        percentile = words().dice.percentile
        self.assertEqual(
            event.lines,
            [
                words().log.table_roll.format(
                    table=title, dice=percentile, roll=roll[FACE], entry=entry
                )
            ],
        )
        self.assertEqual(roll[DIE], "d100")
        self.assertEqual(
            [record["specification"] for record in event.payload[PAYLOAD_ROLLS]],
            [PERCENTILE],
        )
        self.login_as(self.game_master)
        content = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(
            escape(
                words().monsters_panel.tables_die.format(
                    die=percentile, face=roll[FACE]
                )
            ),
            content,
        )
