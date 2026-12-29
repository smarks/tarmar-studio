"""One action, one summary, its dice under it (tarmar-studio #521).

An action's line is drawn from what it keeps: the engine's own summary of
what the figure did is the heading, without the dice it restates, and the
engine's other lines are under it, the summary not printed twice. Each
heading is held to the words it must read, written out here: the dice are
named by each test, and the test wolf's bite, Kael's weapons and their
reach are the fixtures', the same under every canon.
"""

import copy

from django.utils.html import escape

from battle.models import BattleEvent
from expeditions import initiative, undo
from expeditions.combat import SETUP_STANCE
from expeditions.dice import HeldDice
from expeditions.events import record_event
from expeditions.log_entries import (
    Detail,
    LogEntry,
    entry_of,
    heading_of,
    plain_entry_of,
)
from expeditions.models import (
    KIND_ACTION,
    KIND_INITIATIVE_ROLLED,
    KIND_MEMBER_ADDED,
    KIND_SURVIVAL_SAVE,
    ExpeditionEvent,
    ExpeditionFigure,
    Seat,
)
from expeditions.resolve import (
    PAYLOAD_ENGINE,
    PAYLOAD_SETUP,
    ROLL_STATED,
    ROLLS,
    resolve_own_action,
)
from expeditions.seating import DEFENDING
from expeditions.services import ExpeditionRefusal, locked
from expeditions.table import ENGINE_EVENT_TYPE, ENGINE_MESSAGE, ENGINE_PAYLOAD
from expeditions.wording import words

from .helpers import set_facts, without_colour
from .test_damage_set import DamageSetTestCase
from .test_encounter_views import found
from .test_resolve import (
    A_FUMBLE_DROPPING,
    A_HIT,
    A_MISS,
    DAMAGE,
    Named,
    ResolveTestCase,
)
from .test_shots import ShotsTestCase
from .test_workbench_resolve import DAMAGE_FACE

#: The wolf's bite on Kael, as each heading must read.
BITE_HIT = "Test Wolf attacks Kael with Bite at 1 hex: hit"
BITE_MISS = "Test Wolf attacks Kael with Bite at 1 hex: miss"
BITE_FUMBLE = "Test Wolf attacks Kael with Bite at 1 hex: fumble"
BITE_FROM_THE_REAR = "Test Wolf attacks Kael from the rear with Bite at 1 hex: miss"
SHOT_HIT = "Kael attacks Test Wolf with Longbow at 6 hexes: hit"
SHOT_MISS = "Kael attacks Test Wolf with Longbow at 6 hexes: miss"
THROW_MISS = "Kael attacks Test Wolf with Dagger at 3 hexes: miss"
STATED = ", dice typed in"

#: An action's line as production keeps it from before #521, from the
#: issue's own example: the sentence named the option in capitals, and the
#: dice line and the engine's summary were the lines under it.
OLDER_MESSAGE = "Headless Man: ATTACK at Vessra Coldwater"
OLDER_ROLL = "Headless Man attack 1d20: [5] = 5 vs TN 18 (need 18+) — miss"
OLDER_SUMMARY = (
    "Headless Man attacks Vessra Coldwater with Bare-handed at 1 hex "
    "(d20 +0 vs TN 18): miss"
)
OLDER_PAYLOAD = {
    "pairing_id": 1,
    "letter": "j",
    "option": "ATTACK",
    "seats": [
        {
            "seat": 1,
            "ref": "figure-1",
            "character_id": None,
            "figure_id": 1,
            "fatigue_lost": 0,
            "body_lost": 0,
            "died": False,
            "table_state_before": {},
            "table_state_after": {},
            "ground_before": [],
            "ground_after": [],
            "opened_fight": False,
        },
        {
            "seat": 2,
            "ref": "member-1",
            "character_id": 1,
            "figure_id": None,
            "fatigue_lost": 0,
            "body_lost": 0,
            "died": False,
            "table_state_before": {},
            "table_state_after": {},
            "ground_before": [],
            "ground_after": [],
            "opened_fight": False,
        },
    ],
    "rolls": [
        {
            "purpose": "attack",
            "specification": "1d20",
            "faces": [5],
            "modifier": 0,
            "total": 5,
            "target_number": 18,
            "outcome": "miss",
            "stated": False,
        }
    ],
    "engine": [
        {
            ENGINE_EVENT_TYPE: BattleEvent.ROLL,
            "actor": "Headless Man",
            "payload": {
                "purpose": "attack",
                "specification": "1d20",
                "faces": [5],
                "modifier": 0,
                "total": 5,
                "target_number": 18,
                "versus": "TN",
                "roll_under": False,
                "outcome": "miss",
            },
            ENGINE_MESSAGE: OLDER_ROLL,
        },
        {
            ENGINE_EVENT_TYPE: BattleEvent.ACTION,
            "actor": "Headless Man",
            "payload": {
                "target": 2,
                "outcome": "miss",
                "arc": "front",
                "ranged": False,
                "attack_roll": 1,
                "weapon": "Bare-handed",
                "distance": 1,
                "to_hit_bonus": 0,
                "target_number": 18,
            },
            ENGINE_MESSAGE: OLDER_SUMMARY,
        },
    ],
}


def summary_message(event: ExpeditionEvent) -> str:
    """The engine's one summary line the action kept, as it kept it."""
    (summary,) = [
        told[ENGINE_MESSAGE]
        for told in event.payload[PAYLOAD_ENGINE]
        if told[ENGINE_EVENT_TYPE] == BattleEvent.ACTION
    ]
    return summary


class AnActionSLineTest(ResolveTestCase):
    def assert_drawn(self, event: ExpeditionEvent, heading: str) -> LogEntry:
        """The heading reads as given; under it, every other line the action
        wrote, in its order, and not the summary; the stored line as it was
        written."""
        entry = entry_of(event)
        self.assertEqual(entry.heading, heading)
        summary = summary_message(event)
        self.assertEqual(
            entry.details,
            tuple(Detail(line) for line in event.lines if line != summary),
        )
        self.assertIn(summary, event.lines)
        self.assertIn(event.payload["option"], event.message)
        return entry

    def test_a_hit_has_its_dice_and_damage_under_its_summary(self):
        entry = self.assert_drawn(self.act([*A_HIT, *DAMAGE]), BITE_HIT)
        # The attack's roll, its damage roll, and the damage taken.
        self.assertEqual(len(entry.details), 3)

    def test_a_miss_has_its_one_roll_under_its_summary(self):
        entry = self.assert_drawn(self.act(A_MISS), BITE_MISS)
        self.assertEqual(len(entry.details), 1)

    def test_a_fumble_has_its_dice_and_what_it_did_under_its_summary(self):
        entry = self.assert_drawn(self.act(A_FUMBLE_DROPPING), BITE_FUMBLE)
        self.assertEqual(len(entry.details), 3)

    def test_a_blow_from_the_rear_says_so_once_in_the_engine_s_words(self):
        set_facts(self.wolf_at_kael.pk, arc="rear", range_hexes="", modifier=0)
        self.assert_drawn(self.act(A_MISS), BITE_FROM_THE_REAR)

    def test_dice_stated_at_the_table_are_said_on_the_heading(self):
        event = self.act(A_MISS)
        event.payload[ROLLS][0][ROLL_STATED] = True
        self.assertEqual(entry_of(event).heading, BITE_MISS + STATED)

    def test_an_own_action_under_nobody_is_the_engine_s_one_line(self):
        """Defend answers with one engine line and no summary event; Sheathe
        with its summary event alone. Either is the heading, nothing under."""
        seat = self.seat(member=self.kael)
        for letter in ("k", "w"):
            with self.subTest(letter=letter):
                with locked(self.expedition.pk, self.game_master) as expedition:
                    event = resolve_own_action(
                        expedition, self.game_master, seat, letter, HeldDice([])
                    )
                (line,) = event.lines
                self.assertNotEqual(event.message, line)
                self.assertEqual(entry_of(event), LogEntry(heading=line))
                self.next_turn()

    def test_any_other_line_is_drawn_as_written(self):
        event = self.expedition.events.create(
            sequence=99,
            kind=KIND_MEMBER_ADDED,
            message="Kael joined",
            lines=["one", "two"],
        )
        self.assertEqual(
            entry_of(event),
            LogEntry(heading="Kael joined", details=(Detail("one"), Detail("two"))),
        )


class HeadingOfTest(ResolveTestCase):
    """The name a line goes by wherever it is quoted."""

    def test_an_action_line_goes_by_its_summary(self):
        event = self.act(A_MISS)
        self.assertNotEqual(event.message, BITE_MISS)
        self.assertEqual(heading_of(event), BITE_MISS)

    def test_any_other_line_goes_by_its_message(self):
        event = self.expedition.events.create(
            sequence=99,
            kind=KIND_MEMBER_ADDED,
            message="Kael joined",
            lines=["one"],
        )
        self.assertEqual(heading_of(event), "Kael joined")


class AnOlderLineTest(ResolveTestCase):
    """Lines already standing on live expeditions, written before #521."""

    def older(self, payload: dict, lines: list[str] | None = None) -> ExpeditionEvent:
        return self.expedition.events.create(
            sequence=99,
            kind=KIND_ACTION,
            message=OLDER_MESSAGE,
            lines=[OLDER_ROLL, OLDER_SUMMARY] if lines is None else lines,
            payload=payload,
        )

    def as_written(self, event: ExpeditionEvent) -> LogEntry:
        return LogEntry(
            heading=event.message,
            details=tuple(Detail(line) for line in event.lines),
        )

    def test_it_is_drawn_as_one_summary_with_its_roll_under_it(self):
        event = ExpeditionEvent.objects.get(pk=self.older(OLDER_PAYLOAD).pk)
        self.assertEqual(
            entry_of(event),
            LogEntry(
                heading=(
                    "Headless Man attacks Vessra Coldwater with Bare-handed "
                    "at 1 hex: miss"
                ),
                details=(Detail(OLDER_ROLL),),
            ),
        )

    def test_with_no_summary_event_among_several_it_is_drawn_as_written(self):
        """Several engine events and none of them the summary: which line
        sums the action up is not known, so none is taken for it."""
        payload = copy.deepcopy(OLDER_PAYLOAD)
        payload[PAYLOAD_ENGINE][1][ENGINE_EVENT_TYPE] = BattleEvent.STATUS
        event = self.older(payload)
        self.assertEqual(entry_of(event), self.as_written(event))

    def test_numbers_that_are_not_whole_numbers_draw_it_as_written(self):
        """A bonus or a Target Number the engine would never write is not
        formatted (it would raise): the line is drawn as stored."""
        for key, value in (
            ("to_hit_bonus", "0"),
            ("to_hit_bonus", None),
            ("to_hit_bonus", True),
            ("target_number", 18.0),
        ):
            with self.subTest(key=key, value=value):
                payload = copy.deepcopy(OLDER_PAYLOAD)
                payload[PAYLOAD_ENGINE][1][ENGINE_PAYLOAD][key] = value
                event = self.older(payload)
                self.assertEqual(entry_of(event), self.as_written(event))
                event.delete()

    def test_a_payload_that_does_not_say_draws_it_as_written(self):
        told = OLDER_PAYLOAD[PAYLOAD_ENGINE]
        reworded = copy.deepcopy(told)
        reworded[1][ENGINE_MESSAGE] = "not the line kept"
        for engine in (None, [], told * 2, reworded, ["not an event", told[1]]):
            with self.subTest(engine=engine):
                event = self.older({**OLDER_PAYLOAD, PAYLOAD_ENGINE: engine})
                self.assertEqual(entry_of(event), self.as_written(event))
                event.delete()


class WhereALineIsNamedTest(ResolveTestCase):
    """Every place that names an action's line names it by its heading."""

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def test_the_log_shows_the_summary_with_the_detail_one_level_in(self):
        event = self.act([*A_HIT, *DAMAGE])
        page = self.client.get(self.url("dashboard")).content.decode()
        drawn = found(
            rf'<li class="expedition-log-entry[^"]*"[^>]*data-event-sequence="{event.sequence}".*?'
            r'<span class="expedition-log-when">',
            page,
        )
        drawn = without_colour(drawn)
        self.assertIn(
            f'<span class="expedition-log-line">{escape(BITE_HIT)}</span>', drawn
        )
        self.assertNotIn(escape(event.message), drawn)
        self.assertNotIn(escape(summary_message(event)), drawn)
        under = found(r'<ul class="expedition-log-under">.*</ul>', drawn)
        for line in event.lines:
            if line != summary_message(event):
                self.assertIn(f"<li>{escape(line)}", under)
        offered = found(r'<span[^>]*id="expedition-undo-would".*?</span>', page)
        self.assertIn(escape(words().log.undo_would.format(line=BITE_HIT)), offered)

    def test_the_undo_s_own_line_names_the_heading(self):
        event = self.act(A_MISS)
        undone = undo.undo(self.expedition.pk, self.game_master, event.sequence)
        self.assertEqual(undone.message, words().log.undone.format(line=BITE_MISS))

    def test_a_page_gone_stale_is_refused_by_the_heading(self):
        event = self.act(A_MISS)
        with self.assertRaises(ExpeditionRefusal) as refused:
            undo.undo(self.expedition.pk, self.game_master, event.sequence - 1)
        self.assertEqual(
            str(refused.exception),
            words().refusals.undo_moved_on.format(line=BITE_MISS),
        )

    def test_a_last_line_that_stands_names_the_action_before_it_by_its_heading(self):
        self.act(A_MISS)
        with locked(self.expedition.pk, self.game_master) as expedition:
            final = record_event(
                expedition,
                KIND_SURVIVAL_SAVE,
                actor=self.game_master,
                final=True,
                name="Someone",
                note=words().log.save_failed,
            )
        self.expedition.refresh_from_db()
        self.assertEqual(
            undo.offer(self.expedition).last_stands,
            words().log.undo_last_stands_instead.format(
                last=final.message, line=BITE_MISS
            ),
        )


class AShotAndAThrowTest(ShotsTestCase):
    def test_each_is_its_summary_with_its_dice_under_it(self):
        for item_id, hexes_away, dice, heading in (
            ("longbow", 6, [*A_HIT, *DAMAGE], SHOT_HIT),
            ("dagger", 3, A_MISS, THROW_MISS),
        ):
            with self.subTest(weapon=item_id):
                self.kael_holds(item_id)
                event = self.act(dice, self.at_range(self.kael_at_wolf, hexes_away))
                entry = entry_of(event)
                self.assertEqual(entry.heading, heading)
                summary = summary_message(event)
                self.assertEqual(
                    [detail.text for detail in entry.details],
                    [line for line in event.lines if line != summary],
                )
                self.next_turn()
                # A dagger thrown lies at the wolf's feet: back in hand.
                Seat.objects.update(table_state={}, ground_weapons=[])

    def test_a_quick_archer_s_two_shots_are_one_heading(self):
        self.kael_holds("longbow")
        bow = self.kael_seated().weapon
        self.kael_holds("longbow", dexterity=bow.double_shot_dex + 2)
        event = self.act(
            [*A_HIT, *DAMAGE, *A_MISS], self.at_range(self.kael_at_wolf, 6)
        )
        entry = entry_of(event)
        self.assertEqual(entry.heading, f"{SHOT_HIT}; then {SHOT_MISS}")
        shots = {
            told[ENGINE_MESSAGE]
            for told in event.payload[PAYLOAD_ENGINE]
            if told[ENGINE_EVENT_TYPE] == BattleEvent.ACTION
        }
        self.assertEqual(len(shots), 2)
        self.assertEqual(
            [detail.text for detail in entry.details],
            [line for line in event.lines if line not in shots],
        )


class ASettingTest(DamageSetTestCase):
    def test_the_blow_played_again_is_drawn_under_the_setting_as_an_action(self):
        setting = self.set_after(self.bitten(), 1, 0)
        entry = entry_of(setting)
        self.assertEqual(entry.heading, setting.message)
        (blow,) = entry.details
        self.assertEqual(blow.text, BITE_HIT)
        summary = summary_message(setting)
        self.assertEqual(
            blow.under, tuple(line for line in setting.lines if line != summary)
        )

    def test_the_dice_it_set_aside_are_under_it_beside_the_blow(self):
        setting = self.set_after(self.bitten(), 1, 0)
        left_over = "The blow's dice the setting no longer asked for"
        setting.lines = [*setting.lines, left_over]
        entry = entry_of(setting)
        self.assertEqual(entry.details[-1], Detail(left_over))
        self.assertNotIn(left_over, entry.details[0].under)

    def test_a_blow_met_with_a_response_is_the_same_one_summary(self):
        """Kael defends against the bite: the action's line is the bite's
        one summary, with its roll under it."""
        self.chosen(DEFENDING)
        event = self.resolve_now(Named((self.hit() - 1,)))
        self.assertEqual(event.kind, KIND_ACTION)
        self.assertEqual(event.payload[PAYLOAD_SETUP][SETUP_STANCE][1][DEFENDING], True)
        entry = entry_of(event)
        self.assertEqual(entry.heading, BITE_MISS)
        self.assertEqual(
            entry.details,
            tuple(
                Detail(line) for line in event.lines if line != summary_message(event)
            ),
        )

    def test_the_workbench_draws_its_outcome_as_the_log_does(self):
        """What the action did, above the choices as the last blow (#520):
        the summary, and the dice under it, never beside it."""
        self.chosen()
        self.throw(self.hit(), DAMAGE_FACE)
        event = self.accept()
        after = self.read().last_blow
        assert after is not None
        self.assertEqual(after.entry, plain_entry_of(event, ()))
        self.assertEqual(after.entry.heading, BITE_HIT)
        self.assertNotIn(
            summary_message(event), [detail.text for detail in after.entry.details]
        )
        self.login_as(self.game_master)
        bench = found(
            r'<div class="expedition-workbench-outcome".*?</div>',
            self.client.get(self.url("dashboard")).content.decode(),
        )
        self.assertIn(
            f'<p class="expedition-workbench-outcome-summary">{escape(BITE_HIT)}</p>',
            bench,
        )
        under = found(r'<ul class="expedition-log-under">.*</ul>', bench)
        for detail in after.entry.details:
            self.assertIn(f"<li>{escape(detail.text)}", under)

    def test_the_workbench_leaves_the_engine_s_asides_to_the_log(self):
        """The number a roll was measured against with them, and nothing of
        a name, nor how the die was made. No "TN" is on the combat panel."""
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            display_name="Fang (old)"
        )
        self.chosen()
        self.throw(self.hit(), DAMAGE_FACE)
        event = self.accept()
        logged = [detail.text for detail in entry_of(event).details]
        self.assertTrue(any(" vs TN " in line for line in logged), logged)
        self.assertTrue(any("stopped by armour" in line for line in logged), logged)
        last = self.read().last_blow
        assert last is not None
        self.assertEqual(
            last.entry.heading, "Fang (old) attacks Kael with Bite at 1 hex: hit"
        )
        attack, damage, taken = (detail.text for detail in last.entry.details)
        self.assertRegex(
            attack, r"^Fang \(old\) attack 1d20: \[\d+\] \(rolled\) \+\d+ = \d+ — hit$"
        )
        self.assertRegex(damage, r"^Fang \(old\) damage .* \(rolled\) .*= \d+$")
        self.assertRegex(taken, r"^Kael takes \d+ damage$")
        self.login_as(self.game_master)
        page = self.client.get(self.url("dashboard")).content.decode()
        start = page.index('data-expedition-panel="combat"')
        panel = page[start : page.index('id="expedition-log"')]
        self.assertIn("expedition-workbench-last-blow", panel)
        self.assertNotRegex(panel, r"\bTN\b")

    def test_a_roll_that_must_not_pass_a_number_leaves_it_out_too(self):
        roll = {
            ENGINE_EVENT_TYPE: BattleEvent.ROLL,
            ENGINE_PAYLOAD: {
                "versus": "DEX",
                "target_number": 12,
                "roll_under": True,
            },
        }
        line = "Kael draw dagger 3d6: 9 (typed in) = 9 vs DEX 12 (need 12 or less) — ok"
        event = ExpeditionEvent(
            kind=KIND_ACTION, message="", lines=[line], payload={PAYLOAD_ENGINE: [roll]}
        )
        self.assertEqual(
            plain_entry_of(event, ()).details,
            (Detail("Kael draw dagger 3d6: 9 (typed in) = 9 — ok"),),
        )


class TheEngineSOtherSummariesTest(ResolveTestCase):
    def test_initiative_keeps_its_rolls_and_not_the_order_its_line_gives(self):
        self.seat(member=self.kael)
        self.seat(figure=self.wolf)
        self.next_turn()
        line = self.roll_initiative_as_shown()
        self.assertEqual(line.kind, KIND_INITIATIVE_ROLLED)
        # One line a roll, and nothing else: the order is the line's own.
        self.assertEqual(len(line.lines), len(line.payload[initiative.PAYLOAD_ROLLS]))
        self.assertTrue(line.lines)
