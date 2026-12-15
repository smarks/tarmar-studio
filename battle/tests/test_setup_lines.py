"""Lines filed before the first turn are the battle's setup (#351).

A classic battle's crossing notes ("Re-armed from the classic weapon table:
...") were filed under turn 1, so while the first turn waited on a player
the log showed a "Turn 1" group holding only those notes above the "Turn 1
so far" section (#330), two headings for one turn, as though turn 1 had been
played. The same class reached Tarmar: a control change made before the
first Advance was filed under turn 0 and headed "Turn 0"; and in a classic
battle such a change landed in a turn-0 group beneath the notes' turn-1
group.

Every line filed before the first turn now carries
:attr:`BattleEvent.SETUP_TURN`, and the log heads that group with
[battle_log] setup_heading. These pin the filing, the page, the finished
log, a restart, the log's turn window and the migration that moves the
notes already filed.
"""

import json
import re
from importlib import import_module

from django.apps import apps
from django.urls import reverse

from battle import control
from battle.models import Battle, BattleEvent
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.services import (
    advance_turn,
    create_battle,
    restart_battle,
    set_combatant_control_mode,
)
from battle.tests.test_stalemate import advance_until_over
from battle.views import LOG_TURN_WINDOW, event_turns, turn_heading, windowed_events
from battle.wording import words
from common.test_helpers import BaseTestCase, sentence_parts
from gm import battle_report
from gm.models import GMSession

from .test_event_partials import lines_played

#: The seed under which a classic battle of two crosses with a re-armed
#: figure, and its first figure, played by hand, is asked after the AI's
#: has acted (the #339 classic case).
CLASSIC_PAUSE_SEED = 1
#: A turn group's section and heading, as battle/_turn_group.html renders them.
TURN_GROUP = re.compile(
    r'<section class="turn-group" data-turn="(\d+)">\s*<h3>(.*?)</h3>', re.DOTALL
)
#: The turn so far's heading, as battle/_turn_so_far.html renders it.
SO_FAR_HEADING = re.compile(
    r'<section id="battle-turn-so-far"[^>]*>\s*<h3>(.*?)</h3>', re.DOTALL
)
#: The migration that moves the crossing notes already filed.
MIGRATION = import_module("battle.migrations.0024_crossing_notes_are_setup")


def re_armed_opening() -> str:
    """The words a re-arm note starts with, before the names it lists."""
    return sentence_parts(words().services.re_armed)[0]


def is_re_arm(event: BattleEvent) -> bool:
    return event.message.startswith(re_armed_opening())


class SetupHeadingTest(BaseTestCase):
    def test_the_setup_turn_is_headed_as_the_setup_and_a_turn_by_its_number(self):
        said = words().battle_log
        self.assertEqual(turn_heading(BattleEvent.SETUP_TURN), said.setup_heading)
        self.assertEqual(turn_heading(1), said.turn_heading.format(turn=1))
        self.assertEqual(turn_heading(12), said.turn_heading.format(turn=12))
        self.assertNotIn("{", said.setup_heading)


class ClassicCrossingIsSetupTest(BaseTestCase):
    """A classic battle whose first turn waits on a player after the AI acted."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        battle = create_battle(
            self.dm,
            name="Crossed",
            count=2,
            seed=CLASSIC_PAUSE_SEED,
            rules_profile=CLASSIC_PROFILE,
        )
        self.created = battle
        self.seated = battle.combatants.order_by("pk").first().pk

    def pause(self) -> Battle:
        set_combatant_control_mode(self.created.pk, self.seated, control.MANUAL)
        battle, _events = advance_turn(self.created.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        return battle

    def test_the_crossing_notes_are_filed_as_the_setup(self):
        notes = list(self.created.events.all())
        self.assertTrue(any(is_re_arm(note) for note in notes))
        self.assertEqual({note.turn for note in notes}, {BattleEvent.SETUP_TURN}, notes)

    def test_a_control_change_before_the_first_turn_joins_the_notes(self):
        """One setup group, the notes then the change, as they were filed."""
        battle = self.pause()

        groups = event_turns(battle.events.all())

        self.assertEqual([group["turn"] for group in groups], [BattleEvent.SETUP_TURN])
        lines = lines_played(groups[0])
        self.assertTrue(is_re_arm(lines[0]))
        self.assertEqual(lines[-1].event_type, BattleEvent.STATUS)

    def test_a_paused_first_turn_shows_one_turn_1_heading(self):
        battle = self.pause()
        self.login_as(self.dm)

        page = self.client.get(reverse("battle:detail", args=[battle.pk]))

        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        groups = TURN_GROUP.findall(html)
        self.assertEqual(
            groups, [(str(BattleEvent.SETUP_TURN), words().battle_log.setup_heading)]
        )
        so_far = SO_FAR_HEADING.findall(html)
        self.assertEqual(so_far, [words().battle_log.so_far_heading.format(turn=1)])
        self.assertIn(re_armed_opening(), html)
        # The turn so far heads the log; the setup is its oldest, so its last.
        # Was: the setup above it, the log reading oldest first (#364).
        self.assertLess(
            html.index('id="battle-turn-so-far"'),
            html.index('class="turn-group" data-turn="0"'),
        )

    def test_a_finished_battle_reads_each_turn_once_down_to_the_setup(self):
        """Was: the setup, then each turn; the log now reads newest first
        (tarmar-studio #364)."""
        battle = create_battle(
            self.dm, name="Gold", count=4, seed=42, rules_profile=CLASSIC_PROFILE
        )
        battle = advance_until_over(battle, cap=300)

        groups = event_turns(battle.events.all())
        turns = [group["turn"] for group in groups]

        self.assertEqual(
            turns, list(range(battle.turn_number, BattleEvent.SETUP_TURN - 1, -1))
        )
        self.assertEqual(groups[-1]["heading"], words().battle_log.setup_heading)
        self.assertTrue(all(is_re_arm(line) for line in lines_played(groups[-1])))
        self.assertFalse(
            any(
                is_re_arm(line) for group in groups[:-1] for line in lines_played(group)
            )
        )
        self.assertEqual(
            groups[-2]["heading"], words().battle_log.turn_heading.format(turn=1)
        )

    def test_a_restart_keeps_the_notes_as_the_setup(self):
        battle = self.pause()

        restart_battle(battle.pk, is_game_master=True)

        kept = list(Battle.objects.get(pk=battle.pk).events.all())
        self.assertTrue(kept)
        self.assertTrue(all(is_re_arm(line) for line in kept))
        self.assertEqual({line.turn for line in kept}, {BattleEvent.SETUP_TURN})


class TarmarControlChangeIsSetupTest(BaseTestCase):
    def test_a_change_before_the_first_advance_is_headed_as_the_setup(self):
        dm = self.create_dm()
        battle = create_battle(dm, name="Handed over", count=2, seed=1)
        seated = battle.combatants.order_by("pk").first().pk

        set_combatant_control_mode(battle.pk, seated, control.MANUAL)

        battle = Battle.objects.get(pk=battle.pk)
        groups = event_turns(battle.events.all())
        self.assertEqual(
            [(group["turn"], group["heading"]) for group in groups],
            [(BattleEvent.SETUP_TURN, words().battle_log.setup_heading)],
        )
        self.assertEqual(battle.rules_profile, TARMAR_PROFILE)


class TurnWindowCountsTurnsTest(BaseTestCase):
    """The log's window counts the turns it holds back; the setup is not one."""

    def setUp(self):
        super().setUp()
        self.battle = create_battle(
            self.create_dm(),
            name="Long",
            count=2,
            seed=CLASSIC_PAUSE_SEED,
            rules_profile=CLASSIC_PROFILE,
        )
        self.next_sequence = self.battle.events.count()

    def play_turns(self, last: int) -> None:
        """One line for each turn from 1 to ``last``."""
        BattleEvent.objects.bulk_create(
            BattleEvent(
                battle=self.battle,
                turn=turn,
                phase=0,
                sequence=self.next_sequence + turn,
                event_type=BattleEvent.INFO,
                message=f"turn {turn}",
            )
            for turn in range(1, last + 1)
        )

    def test_a_full_window_holds_nothing_back(self):
        self.play_turns(LOG_TURN_WINDOW)

        events, earlier_turns = windowed_events(self.battle, show_all=False)

        self.assertEqual(earlier_turns, 0)
        self.assertEqual(len(events), self.battle.events.count())

    def test_the_turns_held_back_are_counted_without_the_setup(self):
        self.play_turns(LOG_TURN_WINDOW + 2)

        events, earlier_turns = windowed_events(self.battle, show_all=False)

        self.assertEqual(earlier_turns, 2)
        self.assertEqual({event.turn for event in events}, set(range(3, 13)))


class CrossingMigrationTest(BaseTestCase):
    """The migration moves the notes filed under turn 1, and the marks a Game
    Master session filed against them, and moves them back."""

    def setUp(self):
        super().setUp()
        self.battle = create_battle(
            self.create_dm(),
            name="Filed before",
            count=2,
            seed=CLASSIC_PAUSE_SEED,
            rules_profile=CLASSIC_PROFILE,
        )
        self.note = self.battle.events.get()
        # As the earlier release filed it: under turn 1.
        BattleEvent.objects.filter(pk=self.note.pk).update(turn=MIGRATION.OPENING_TURN)
        self.note.refresh_from_db()
        self.play_line = BattleEvent.objects.create(
            battle=self.battle,
            turn=1,
            phase=0,
            sequence=self.note.sequence + 1,
            event_type=BattleEvent.INFO,
            message="turn 1",
        )
        self.session = GMSession.objects.create(user=self.create_user("gmuser"))
        self.session.history_json = json.dumps(
            [
                {"role": "user", "content": "hello"},
                self.entry(self.note),
                self.entry(self.play_line),
            ]
        )
        self.session.save()

    def entry(self, event: BattleEvent) -> dict:
        return battle_report.battle_entry(
            "a block",
            battle=self.battle,
            sequence=event.sequence,
            turn=event.turn,
            mark=battle_report.event_mark(event),
        )

    def history(self) -> list[dict]:
        self.session.refresh_from_db()
        return json.loads(self.session.history_json)

    def marks(self) -> list[str | None]:
        return [entry.get(MIGRATION.MARK_KEY) for entry in self.history()]

    def turns(self) -> list[int | None]:
        return [entry.get(MIGRATION.TURN_KEY) for entry in self.history()]

    def test_the_mark_is_pinned_as_the_session_wrote_it_on_the_day(self):
        """The migration's own copy of ``event_mark``, pinned to the hashes
        the sessions held when it was written, so a later change to the live
        function cannot pass or fail it."""
        line = "Re-armed from the classic weapon table: Ada."
        self.assertEqual(MIGRATION.line_mark(1, line), "312490ff0a79601b")
        self.assertEqual(MIGRATION.line_mark(0, line), "1404667a9759df10")

    def test_forwards_moves_the_note_and_its_mark_and_nothing_else(self):
        play_mark = battle_report.event_mark(self.play_line)

        MIGRATION.forwards(apps, None)

        self.note.refresh_from_db()
        self.play_line.refresh_from_db()
        self.assertEqual(self.note.turn, BattleEvent.SETUP_TURN)
        self.assertEqual(self.play_line.turn, 1)
        self.assertEqual(
            self.marks(), [None, battle_report.event_mark(self.note), play_mark]
        )
        self.assertEqual(self.turns(), [None, BattleEvent.SETUP_TURN, 1])
        position = battle_report.FiledPosition(
            sequence=self.note.sequence,
            mark=battle_report.event_mark(self.note),
            ended=False,
        )
        self.assertFalse(battle_report.restarted_since(self.battle, position))

    def test_backwards_restores_both(self):
        before = self.history()

        MIGRATION.forwards(apps, None)
        MIGRATION.backwards(apps, None)

        self.note.refresh_from_db()
        self.assertEqual(self.note.turn, MIGRATION.OPENING_TURN)
        self.assertEqual(self.history(), before)
