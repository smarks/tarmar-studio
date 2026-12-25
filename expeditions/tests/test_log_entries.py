"""One action, one summary, its dice under it (tarmar-studio #521).

An action's line is drawn from what it keeps: the engine's own summary of
what the figure did is the heading, without the dice it restates, and the
engine's other lines are under it, the summary not printed twice. What each
heading says is held to the engine's own summary event, never to words
written here.
"""

from django.utils.html import escape

from expeditions import initiative
from expeditions.combat import SETUP_STANCE
from expeditions.log_entries import (
    ENGINE_DICE_CLAUSE,
    SUMMARY_EVENT,
    Detail,
    LogEntry,
    entry_of,
)
from expeditions.models import (
    KIND_ACTION,
    KIND_INITIATIVE_ROLLED,
    KIND_MEMBER_ADDED,
    ExpeditionEvent,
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
from expeditions.services import locked
from expeditions.table import ENGINE_PAYLOAD
from expeditions.wording import words

from .helpers import set_facts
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


def summaries(event: ExpeditionEvent) -> list[dict]:
    """The engine's events that sum up what the figure did."""
    return [
        told
        for told in event.payload[PAYLOAD_ENGINE]
        if told["event_type"] == SUMMARY_EVENT
    ]


def plain(told: dict) -> str:
    """An engine summary without the dice clause, as its own numbers fill it."""
    numbers = told[ENGINE_PAYLOAD]
    clause = ENGINE_DICE_CLAUSE.format(
        bonus=numbers["to_hit_bonus"], target_number=numbers["target_number"]
    )
    assert clause in told["message"], "the engine's summary restates its dice"
    return told["message"].replace(clause, "")


def heading(summary: str, stated: str = "") -> str:
    return words().log.action_summary.format(summary=summary, stated=stated)


class AnActionSLineTest(ResolveTestCase):
    def assert_one_summary(self, event: ExpeditionEvent) -> LogEntry:
        """The heading is the engine's one summary; under it, every other
        line the action wrote, in its order, and not the summary."""
        (summary,) = summaries(event)
        entry = entry_of(event)
        self.assertEqual(entry.heading, heading(plain(summary)))
        self.assertEqual(
            entry.details,
            tuple(Detail(line) for line in event.lines if line != summary["message"]),
        )
        self.assertNotIn(summary["message"], [detail.text for detail in entry.details])
        # The stored line is as it was written.
        self.assertIn(summary["message"], event.lines)
        self.assertIn(event.payload["option"], event.message)
        self.assertNotIn(event.payload["option"], entry.heading)
        return entry

    def test_a_hit_has_its_dice_and_damage_under_its_summary(self):
        entry = self.assert_one_summary(self.act([*A_HIT, *DAMAGE]))
        # The attack's roll, its damage roll, and the damage taken.
        self.assertEqual(len(entry.details), 3)

    def test_a_miss_has_its_one_roll_under_its_summary(self):
        entry = self.assert_one_summary(self.act(A_MISS))
        self.assertEqual(len(entry.details), 1)

    def test_a_fumble_has_its_dice_and_what_it_did_under_its_summary(self):
        entry = self.assert_one_summary(self.act(A_FUMBLE_DROPPING))
        self.assertEqual(len(entry.details), 3)

    def test_a_blow_from_the_rear_says_so_once_in_the_engine_s_words(self):
        set_facts(self.wolf_at_kael.pk, arc="rear", range_hexes="", modifier=0)
        event = self.act(A_MISS)
        entry = self.assert_one_summary(event)
        (summary,) = summaries(event)
        self.assertEqual(summary[ENGINE_PAYLOAD]["arc"], "rear")
        self.assertIn(summary[ENGINE_PAYLOAD]["arc"], entry.heading)

    def test_an_own_action_under_nobody_is_the_engine_s_one_line(self):
        """Defend answers with one engine line, no summary event: it is the
        heading, with nothing under it. Sheathe has a summary event."""
        seat = self.seat(member=self.kael)
        for letter in ("k", "w"):
            with self.subTest(letter=letter):
                with locked(self.expedition.pk, self.game_master) as expedition:
                    event = resolve_own_action(
                        expedition, self.game_master, seat, letter
                    )
                (line,) = event.lines
                self.assertEqual(entry_of(event), LogEntry(heading=heading(line)))
                self.next_turn()

    def test_dice_stated_at_the_table_are_said_on_the_heading(self):
        event = self.act(A_MISS)
        event.payload[ROLLS][0][ROLL_STATED] = True
        (summary,) = summaries(event)
        self.assertEqual(
            entry_of(event).heading,
            heading(plain(summary), words().log.action_stated),
        )

    def test_a_line_whose_payload_does_not_say_is_drawn_as_written(self):
        event = self.act(A_MISS)
        as_written = LogEntry(
            heading=event.message, details=tuple(Detail(line) for line in event.lines)
        )
        told = event.payload[PAYLOAD_ENGINE]
        # The engine's summary no longer the line kept for it.
        reworded = [
            {**one, "message": "not the engine's"}
            if one["event_type"] == SUMMARY_EVENT
            else one
            for one in told
        ]
        for broken in (
            {},
            {PAYLOAD_ENGINE: []},
            {PAYLOAD_ENGINE: told * 2},
            {PAYLOAD_ENGINE: reworded},
        ):
            with self.subTest(payload=broken):
                event.payload = broken
                self.assertEqual(entry_of(event), as_written)

    def test_a_line_written_before_is_drawn_the_same_way(self):
        """A line as production keeps it from before this change: the same
        payload and lines, read back from the database."""
        written = self.act([*A_HIT, *DAMAGE])
        stored = ExpeditionEvent.objects.get(pk=written.pk)
        self.assertEqual(entry_of(stored), entry_of(written))
        self.assertNotEqual(entry_of(stored).heading, stored.message)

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


class TheDashboardDrawsItTest(ResolveTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def test_the_log_shows_the_summary_with_the_detail_one_level_in(self):
        event = self.act([*A_HIT, *DAMAGE])
        entry = entry_of(event)
        page = self.client.get(self.url("dashboard")).content.decode()
        drawn = found(
            rf'<li class="expedition-log-entry[^"]*"[^>]*data-event-sequence="{event.sequence}".*?'
            r'<span class="expedition-log-when">',
            page,
        )
        self.assertIn(
            f'<span class="expedition-log-line">{escape(entry.heading)}</span>', drawn
        )
        self.assertNotIn(escape(event.message), drawn)
        under = found(r'<ul class="expedition-log-under">.*</ul>', drawn)
        for detail in entry.details:
            self.assertIn(f"<li>{escape(detail.text)}", under)
        (summary,) = summaries(event)
        self.assertNotIn(escape(summary["message"]), drawn)
        # Undo names the action by the same heading.
        offered = found(r'<span[^>]*id="expedition-undo-would".*?</span>', page)
        self.assertIn(
            escape(words().log.undo_would.format(line=entry.heading)), offered
        )


class AShotAndAThrowTest(ShotsTestCase):
    def test_each_is_its_summary_with_its_dice_under_it(self):
        for item_id, hexes_away, dice in (
            ("longbow", 6, [*A_HIT, *DAMAGE]),
            ("dagger", 3, A_MISS),
        ):
            with self.subTest(weapon=item_id):
                self.kael_holds(item_id)
                event = self.act(dice, self.at_range(self.kael_at_wolf, hexes_away))
                (summary,) = summaries(event)
                self.assertTrue(summary[ENGINE_PAYLOAD]["ranged"])
                entry = entry_of(event)
                self.assertEqual(entry.heading, heading(plain(summary)))
                self.assertEqual(
                    [detail.text for detail in entry.details],
                    [line for line in event.lines if line != summary["message"]],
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
        shots = summaries(event)
        self.assertEqual(len(shots), 2)
        entry = entry_of(event)
        self.assertEqual(
            entry.heading,
            heading(words().log.action_summary_joiner.join(map(plain, shots))),
        )
        messages = {shot["message"] for shot in shots}
        self.assertEqual(
            [detail.text for detail in entry.details],
            [line for line in event.lines if line not in messages],
        )


class ASettingTest(DamageSetTestCase):
    def test_the_blow_played_again_is_drawn_under_the_setting_as_an_action(self):
        action = self.bitten()
        setting = self.set(action, 1, 0)
        (summary,) = summaries(setting)
        entry = entry_of(setting)
        self.assertEqual(entry.heading, setting.message)
        (blow,) = entry.details
        self.assertEqual(blow.text, heading(plain(summary)))
        self.assertEqual(
            blow.under,
            tuple(line for line in setting.lines if line != summary["message"]),
        )

    def test_the_dice_it_set_aside_are_under_it_beside_the_blow(self):
        action = self.bitten()
        setting = self.set(action, 1, 0)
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
        (summary,) = summaries(event)
        entry = entry_of(event)
        self.assertEqual(entry.heading, heading(plain(summary)))
        self.assertEqual(
            entry.details,
            tuple(Detail(line) for line in event.lines if line != summary["message"]),
        )


class TheEngineSOtherSummariesTest(ResolveTestCase):
    def test_initiative_keeps_its_rolls_and_not_the_order_its_line_gives(self):
        self.seat(member=self.kael)
        self.seat(figure=self.wolf)
        self.next_turn()
        line = self.expedition.events.filter(kind=KIND_INITIATIVE_ROLLED).latest(
            "sequence"
        )
        # One line a roll, and nothing else: the order is the line's own.
        self.assertEqual(len(line.lines), len(line.payload[initiative.PAYLOAD_ROLLS]))
        self.assertTrue(line.lines)
