"""How a line came out is coloured in the log by what it means for the party:
good, bad or neither (tarmar-studio #551).

Each test reads the marks off the entry the log is drawn from: the marked
words, and the tone each has. The sides and outcomes are the record's, so the
lines are built both by playing them and, for the rule table and for lines
from before a key was kept, by hand.
"""

import copy
from dataclasses import replace
from typing import Any

from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from django.utils.html import escape

from battle.models import BattleEvent
from characters.models import Character
from characters.services import MARKED_DEAD, apply_death
from common.rolling import pinned_dice
from expeditions import days as day_count
from expeditions import encounters, falls, undo
from expeditions.combat import figure_ref
from expeditions.encounters import PAYLOAD_FIGURE, remove_figure
from expeditions.log_entries import (
    Coloured,
    LogEntry,
    Tone,
    coloured_entry_of,
    entry_of,
    heading_of,
)
from expeditions.models import (
    KIND_ACTION,
    KIND_DAMAGE_SET,
    KIND_DAYS,
    KIND_DEATH,
    KIND_ENCOUNTER_ROLLED,
    KIND_REVIVE,
    KIND_SURVIVAL_SAVE,
    ExpeditionEvent,
    ExpeditionFigure,
)
from expeditions.resolve import PAYLOAD_ENGINE, PAYLOAD_SEATS, SEAT_FIGURE
from expeditions.services import (
    PAYLOAD_CHARACTER,
    PAYLOAD_SAVED,
    mark_member_dead,
    remove_member,
)
from expeditions.table import ENGINE_EVENT_TYPE, ENGINE_MESSAGE, ENGINE_PAYLOAD
from expeditions.templatetags.expeditions import outcomes_coloured
from expeditions.wording import words

from .helpers import pair, survival_save_showing
from .test_damage_set import DamageSetTestCase
from .test_day_encounters import (
    CheckedDays,
    days_rolled,
    met_by_day_and_followed_up,
    met_by_day_only,
    nothing_met,
    seed_showing,
)
from .test_encounter_views import found
from .test_falls import FAILED, MADE, FallTestCase
from .test_log_entries import OLDER_PAYLOAD
from .test_resolve import (
    A_CRITICAL,
    A_FUMBLE_DROPPING,
    A_FUMBLE_OFF_BALANCE,
    A_FUMBLE_STRAINING,
    A_HIT,
    A_MISS,
    A_SEVERE_CRITICAL,
    DAMAGE,
    ResolveTestCase,
)
from .test_shots import ShotsTestCase

GOOD, BAD, NEUTRAL = Tone.GOOD, Tone.BAD, Tone.NEUTRAL
#: Seats as an action's line keeps them: a member's names no figure.
MEMBER = {"seat": 1, "ref": "member-1", "character_id": 1, SEAT_FIGURE: None}
MONSTER = {"seat": 2, "ref": "figure-1", "character_id": None, SEAT_FIGURE: 1}
PERSON = {"seat": 3, "ref": "figure-2", "character_id": 9, SEAT_FIGURE: 2}

type Marks = list[tuple[str, Tone]]


def marks(line: Coloured) -> Marks:
    """The words marked in a line, each with its tone."""
    return [(piece.words, piece.tone) for piece in line.pieces if piece.tone]


def marks_of(event: ExpeditionEvent) -> tuple[Marks, list[Marks]]:
    """The marks in an entry's heading, and in each line under it."""
    entry = coloured_entry_of(event)
    return marks(entry.heading), [marks(detail.text) for detail in entry.details]


def blow(
    outcome: str, acting: dict | None, target: dict | None, **changes: Any
) -> ExpeditionEvent:
    """A blow's line as the log keeps one, come to ``outcome``, between two
    seats; not saved."""
    payload = copy.deepcopy(OLDER_PAYLOAD)
    payload[PAYLOAD_SEATS] = [seat for seat in (acting, target) if seat is not None]
    lines = []
    for told in payload[PAYLOAD_ENGINE]:
        told[ENGINE_PAYLOAD]["outcome"] = outcome
        told[ENGINE_MESSAGE] = told[ENGINE_MESSAGE].removesuffix("miss") + outcome
        lines.append(told[ENGINE_MESSAGE])
    return ExpeditionEvent(
        kind=KIND_ACTION,
        message="as stored",
        lines=lines,
        payload=payload | changes,
    )


class TheRuleTableTest(SimpleTestCase):
    """Every outcome of a blow, on both sides, by what the line kept."""

    #: The outcome, and what it means struck by one of the party at an enemy,
    #: by an enemy at one of the party, between two of the party, and between
    #: two enemies.
    TABLE = (
        ("hit", GOOD, BAD, BAD, NEUTRAL),
        ("critical", GOOD, BAD, BAD, NEUTRAL),
        ("severe critical", GOOD, BAD, BAD, NEUTRAL),
        ("miss", NEUTRAL, NEUTRAL, NEUTRAL, NEUTRAL),
        ("fumble", BAD, GOOD, BAD, GOOD),
    )

    def test_each_outcome_has_one_colour_in_its_heading_and_on_its_dice(self):
        for outcome, at_an_enemy, at_a_member, own_side, their_own in self.TABLE:
            for enemy in (MONSTER, PERSON):
                for acting, target, tone in (
                    (MEMBER, enemy, at_an_enemy),
                    (enemy, MEMBER, at_a_member),
                    (MEMBER, MEMBER, own_side),
                    (enemy, MONSTER, their_own),
                ):
                    with self.subTest(outcome=outcome, acting=acting, target=target):
                        event = blow(outcome, acting, target)
                        self.assertEqual(
                            marks_of(event), ([(outcome, tone)], [[(outcome, tone)]])
                        )

    def test_only_the_colour_is_added_to_the_words(self):
        for outcome, *_tones in self.TABLE:
            event = blow(outcome, MONSTER, MEMBER)
            entry = coloured_entry_of(event)
            plain = entry_of(event)
            self.assertEqual(entry.heading.text, plain.heading)
            self.assertEqual(
                [detail.text.text for detail in entry.details],
                [detail.text for detail in plain.details],
            )

    def test_a_name_that_holds_the_outcome_s_word_is_not_what_is_marked(self):
        event = blow("hit", MONSTER, MEMBER)
        event.payload = copy.deepcopy(event.payload)
        for told in event.payload[PAYLOAD_ENGINE]:
            told["actor"] = "The hit"
            told[ENGINE_MESSAGE] = told[ENGINE_MESSAGE].replace(
                "Headless Man", "The hit"
            )
        event.lines = [told[ENGINE_MESSAGE] for told in event.payload[PAYLOAD_ENGINE]]
        heading = coloured_entry_of(event).heading
        self.assertEqual(marks(heading), [("hit", BAD)])
        self.assertEqual(heading.pieces[-1].words, "hit")
        self.assertTrue(heading.pieces[0].words.startswith("The hit attacks"))

    def test_the_rest_of_the_dice_of_a_blow(self):
        """The confirming roll of a critical, and what a fumble did."""
        for purpose, outcome, tone in (
            ("confirm", "severe critical confirmed", BAD),
            ("confirm", "not confirmed, ordinary critical", NEUTRAL),
            ("fumble", "Off-balance", GOOD),
        ):
            with self.subTest(outcome=outcome):
                event = blow("critical", MONSTER, MEMBER)
                line = f"Headless Man {purpose} 1d20: [5] = 5 — {outcome}"
                event.payload[PAYLOAD_ENGINE].insert(
                    1,
                    {
                        ENGINE_EVENT_TYPE: BattleEvent.ROLL,
                        "actor": "Headless Man",
                        ENGINE_PAYLOAD: {"purpose": purpose, "outcome": outcome},
                        ENGINE_MESSAGE: line,
                    },
                )
                event.lines.insert(1, line)
                self.assertEqual(marks_of(event)[1][1], [(outcome, tone)])

    def test_a_dagger_drawn_is_marked_on_its_roll_and_in_its_sentence(self):
        for acting, tone in ((MEMBER, GOOD), (MONSTER, BAD)):
            with self.subTest(tone=tone):
                told_by = {"purpose": "draw dagger", "outcome": "draws it"}
                told = [
                    {
                        ENGINE_EVENT_TYPE: kind,
                        "actor": "Kael",
                        ENGINE_PAYLOAD: told_by,
                        ENGINE_MESSAGE: message,
                    }
                    for kind, message in (
                        (BattleEvent.ROLL, "Kael draw dagger 3d6: [3] = 3 — draws it"),
                        (BattleEvent.ACTION, "Kael draws the Dagger"),
                    )
                ]
                event = ExpeditionEvent(
                    kind=KIND_ACTION,
                    message="as stored",
                    lines=[one[ENGINE_MESSAGE] for one in told],
                    payload={PAYLOAD_ENGINE: told, PAYLOAD_SEATS: [acting]},
                )
                self.assertEqual(
                    marks_of(event), ([("draws", tone)], [[("draws it", tone)]])
                )

    def test_a_sentence_that_does_not_say_its_outcome_gains_no_words(self):
        """The battle log adds the outcome after such a line; this one does
        not, and it is plain."""
        told = {
            ENGINE_EVENT_TYPE: BattleEvent.ACTION,
            "actor": "Kael",
            ENGINE_PAYLOAD: {"purpose": "draw dagger", "outcome": "draws it"},
            ENGINE_MESSAGE: "Kael has the Dagger in hand",
        }
        event = ExpeditionEvent(
            kind=KIND_ACTION,
            message="as stored",
            lines=[told[ENGINE_MESSAGE]],
            payload={PAYLOAD_ENGINE: [told], PAYLOAD_SEATS: [MEMBER]},
        )
        heading = coloured_entry_of(event).heading
        self.assertEqual((heading.text, marks(heading)), (told[ENGINE_MESSAGE], []))

    def test_dice_whose_faces_were_not_listed_are_marked_before_the_note(self):
        event = blow("hit", MONSTER, MEMBER)
        event.lines[0] += ": 17 (typed in)"
        self.assertEqual(marks_of(event), ([("hit", BAD)], [[("hit", BAD)]]))


class WhatALineDidNotKeepTest(SimpleTestCase):
    """A line that does not say whose side or how it came out is plain."""

    def assert_plain(self, event: ExpeditionEvent) -> None:
        heading, details = marks_of(event)
        self.assertEqual((heading, [one for one in details if one]), ([], []))
        self.assertEqual(coloured_entry_of(event).heading.text, heading_of(event))

    def test_a_blow_whose_seats_do_not_say(self):
        silent = {"seat": 1}
        for acting, target in ((silent, silent), (None, None), (MONSTER, silent)):
            with self.subTest(acting=acting, target=target):
                self.assert_plain(blow("hit", acting, target))
        for seats in (None, "seats", [None, None]):
            with self.subTest(seats=seats):
                self.assert_plain(
                    blow("hit", MONSTER, MEMBER, **{PAYLOAD_SEATS: seats})
                )

    def test_a_blow_with_no_outcome_kept(self):
        event = blow("hit", MONSTER, MEMBER)
        for told in event.payload[PAYLOAD_ENGINE]:
            del told[ENGINE_PAYLOAD]["outcome"]
        self.assert_plain(event)

    def test_a_blow_whose_events_are_not_its_lines(self):
        event = blow("hit", MONSTER, MEMBER)
        event.lines = ["other words: hit", "more — hit"]
        self.assert_plain(event)

    def test_a_roll_of_a_kind_that_may_be_another_s(self):
        """The engine says who rolled by name alone, and two may share one."""
        event = blow("hit", MONSTER, MEMBER)
        event.payload[PAYLOAD_ENGINE][0][ENGINE_PAYLOAD]["purpose"] = "concentration"
        self.assertEqual(marks_of(event), ([("hit", BAD)], [[]]))

    def test_a_save_that_does_not_say_how_it_came_out_or_whose_it_was(self):
        message = "Kael: survival save, 3d6: [1, 1, 1] = 3 ≤ 12: survives this turn"
        for payload in ({PAYLOAD_CHARACTER: 1}, {PAYLOAD_SAVED: True}, {}):
            with self.subTest(payload=payload):
                self.assert_plain(
                    ExpeditionEvent(
                        kind=KIND_SURVIVAL_SAVE, message=message, payload=payload
                    )
                )

    def test_a_death_that_does_not_say_whose_it_was(self):
        self.assert_plain(
            ExpeditionEvent(kind=KIND_DEATH, message="Kael: marked dead: a fall")
        )

    def test_any_other_kind_whatever_its_words(self):
        for kind in (KIND_REVIVE, KIND_ENCOUNTER_ROLLED):
            with self.subTest(kind=kind):
                self.assert_plain(
                    ExpeditionEvent(
                        kind=kind,
                        message="hit, miss, an encounter, marked dead",
                        lines=["an encounter — hit"],
                        payload={PAYLOAD_CHARACTER: 1, PAYLOAD_SAVED: True},
                    )
                )


class PlayedHereTest(ResolveTestCase):
    """Lines the dashboard wrote, by whoever acted."""

    def test_the_wolf_s_blows_at_kael(self):
        for dice, outcome, tone, others in (
            ([*A_HIT, *DAMAGE], "hit", BAD, []),
            (A_MISS, "miss", NEUTRAL, []),
            (
                [*A_CRITICAL, *DAMAGE],
                "critical",
                BAD,
                [("not confirmed, ordinary critical", NEUTRAL)],
            ),
            (
                [*A_SEVERE_CRITICAL, *DAMAGE],
                "severe critical",
                BAD,
                [("severe critical confirmed", BAD), ("is bleeding", BAD)],
            ),
        ):
            with self.subTest(outcome=outcome):
                heading, details = marks_of(self.act(dice))
                self.assertEqual(heading, [(outcome, tone)])
                self.assertEqual(
                    [mark for line in details for mark in line],
                    [(outcome, tone), *others],
                )
                self.kael.refresh_from_db()
                type(self.kael).objects.filter(pk=self.kael.pk).update(
                    fatigue_damage=0, body_damage=0
                )
                self.next_turn()

    def test_kael_s_blows_at_the_wolf_and_a_fumble_on_either_side(self):
        kael_at_wolf = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        for pairing, dice, outcome, tone in (
            (kael_at_wolf, [*A_HIT, *DAMAGE], "hit", GOOD),
            (kael_at_wolf, A_MISS, "miss", NEUTRAL),
            (kael_at_wolf, A_FUMBLE_DROPPING, "fumble", BAD),
            (self.wolf_at_kael, A_FUMBLE_DROPPING, "fumble", GOOD),
        ):
            with self.subTest(outcome=outcome, tone=tone):
                heading, details = marks_of(self.act(dice, pairing))
                self.assertEqual(heading, [(outcome, tone)])
                self.assertEqual(details[0], [(outcome, tone)])
                self.assertEqual(
                    {marked for line in details for _words, marked in line}, {tone}
                )
                self.next_turn()

    def test_one_wolf_s_blow_at_another_is_neither(self):
        (mate,) = self.stand()
        pairing = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        heading, _details = marks_of(self.act([*A_HIT, *DAMAGE], pairing))
        self.assertEqual(heading, [("hit", NEUTRAL)])

    def test_a_member_who_left_and_a_figure_removed_are_still_told_apart(self):
        event = self.act([*A_HIT, *DAMAGE])
        remove_member(self.expedition.pk, self.game_master, self.kael.pk)
        remove_figure(self.expedition.pk, self.game_master, self.wolf.pk)
        event = ExpeditionEvent.objects.get(pk=event.pk)
        self.assertEqual(marks_of(event)[0], [("hit", BAD)])

    def test_a_line_undone_has_no_colour(self):
        event = self.act([*A_HIT, *DAMAGE])
        before = entry_of(event)
        undo.undo(self.expedition.pk, self.game_master, event.sequence)
        event = ExpeditionEvent.objects.get(pk=event.pk)
        self.assertIsNotNone(event.undone_at)
        heading, details = marks_of(event)
        self.assertEqual((heading, [one for one in details if one]), ([], []))
        self.assertEqual(entry_of(event), before)

    def test_the_log_alone_is_coloured(self):
        """Undo's sentence, the page's live status and the workbench's
        outcome say the same words plain."""
        self.act([*A_HIT, *DAMAGE])
        self.login_as(self.game_master)
        page = self.client.get(self.url("dashboard")).content.decode()
        coloured = '<span class="expedition-outcome is-bad">hit</span>'
        log = found(r'<ol class="expedition-log".*?</ol>', page)
        self.assertEqual(log.count(coloured), 2)
        self.assertEqual(page.count("expedition-outcome "), 2)
        self.assertIn("expedition-workbench-outcome-summary", page)
        offered = found(r'<span[^>]*id="expedition-undo-would".*?</span>', page)
        self.assertIn("hit", offered)
        self.assertNotIn("<span", offered.removeprefix("<span"))


class WhatBefellTest(ResolveTestCase):
    """What came to a figure, on its own line of an action (#551): what a
    fumble did, a collapse, a wound that bleeds."""

    COLLAPSES = "collapses unconscious"
    BLEEDS = "is bleeding"

    def setUp(self):
        super().setUp()
        self.kael_at_wolf = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)

    def nearly_spent(self) -> None:
        """Kael and every monster with one Fatigue left."""
        self.kael.refresh_from_db()
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.kael.pools()[0] - 1
        )
        for figure in ExpeditionFigure.objects.filter(character=None):
            figure.fatigue_damage = figure.fatigue_maximum - 1
            figure.save(update_fields=["fatigue_damage"])

    def marked_as(self, event: ExpeditionEvent, *said: str) -> Marks:
        """The marks of an entry's lines whose words are among these."""
        _heading, details = marks_of(event)
        return [mark for line in details for mark in line if mark[0] in said]

    def test_a_collapse_is_bad_for_the_party_s_and_good_for_an_enemy_s(self):
        (mate,) = self.stand()
        among_enemies = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        for pairing, tone in (
            (self.kael_at_wolf, GOOD),
            (among_enemies, NEUTRAL),
            (self.wolf_at_kael, BAD),
        ):
            with self.subTest(tone=tone):
                ExpeditionFigure.objects.update(fatigue_damage=0)
                if pairing is not self.kael_at_wolf:
                    # The wolf, felled just now, is up again to strike.
                    self.next_turn()
                self.nearly_spent()
                if pairing is among_enemies:
                    ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
                        fatigue_damage=0
                    )
                if pairing is self.wolf_at_kael:
                    ExpeditionFigure.objects.update(fatigue_damage=0)
                event = self.act([*A_CRITICAL, *DAMAGE], pairing)
                self.assertEqual(marks_of(event)[0], [("critical", tone)])
                self.assertEqual(
                    self.marked_as(event, self.COLLAPSES), [(self.COLLAPSES, tone)]
                )

    def test_a_wound_that_bleeds_is_its_figure_s(self):
        for pairing, tone in ((self.kael_at_wolf, GOOD), (self.wolf_at_kael, BAD)):
            with self.subTest(tone=tone):
                event = self.act([*A_SEVERE_CRITICAL, *DAMAGE], pairing)
                self.assertEqual(
                    self.marked_as(event, self.BLEEDS), [(self.BLEEDS, tone)]
                )
                ExpeditionFigure.objects.update(fatigue_damage=0, body_damage=0)
                self.next_turn()

    def test_what_a_beast_s_fumble_did(self):
        for dice, said in (
            (A_FUMBLE_OFF_BALANCE, "is off-balance"),
            (A_FUMBLE_DROPPING, "stumbles and is off-balance"),
        ):
            with self.subTest(said=said):
                event = self.act(dice)
                self.assertEqual(marks_of(event)[1][-1], [(said, GOOD)])
                self.next_turn()

    def test_what_a_fumble_did_to_a_weapon_in_hand(self):
        guard = self.a_person("guard")
        at_kael = pair(self.expedition.pk, figure_ref(guard.pk), self.kael_ref)
        self.assertEqual(
            marks_of(self.act(A_FUMBLE_STRAINING, at_kael))[1][-1],
            [("takes stress", GOOD)],
        )
        # A second fumble breaks it, and this one leaves them off-balance too.
        self.assertEqual(
            marks_of(self.act(A_FUMBLE_OFF_BALANCE, at_kael))[1][-1],
            [("breaks", GOOD), ("are off-balance", GOOD)],
        )
        other = self.a_person("guard")
        at_kael = pair(self.expedition.pk, figure_ref(other.pk), self.kael_ref)
        ((dropped, tone),) = marks_of(self.act(A_FUMBLE_DROPPING, at_kael))[1][-1]
        self.assertRegex(dropped, "^drops their .+ and fights bare-handed$")
        self.assertEqual(tone, GOOD)

    def test_a_member_s_fumble_is_bad(self):
        event = self.act(A_FUMBLE_OFF_BALANCE, self.kael_at_wolf)
        self.assertEqual(marks_of(event)[1][-1], [("is off-balance", BAD)])

    def test_a_critical_not_confirmed_is_a_hit_in_the_blow_s_own_line(self):
        for pairing, tone in ((self.kael_at_wolf, GOOD), (self.wolf_at_kael, BAD)):
            with self.subTest(tone=tone):
                heading, details = marks_of(self.act([*A_CRITICAL, *DAMAGE], pairing))
                self.assertEqual(heading, [("critical", tone)])
                self.assertEqual(
                    details[:2],
                    [
                        [("critical", tone)],
                        [("not confirmed, ordinary critical", NEUTRAL)],
                    ],
                )
                self.next_turn()

    def test_a_name_that_says_the_same_is_not_what_is_marked(self):
        for name, dice, said in (
            ("The one that is off-balance (lame)", A_FUMBLE_OFF_BALANCE, None),
            ("The one who is bleeding (still)", A_SEVERE_CRITICAL, self.BLEEDS),
        ):
            with self.subTest(name=name):
                Character.objects.filter(pk=self.kael.pk).update(name=name)
                ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
                    display_name=name
                )
                event = self.act([*dice, *DAMAGE])
                (line,) = [
                    detail.text
                    for detail in coloured_entry_of(event).details
                    if marks(detail.text)
                    and marks(detail.text)[0][0] in (said, "is off-balance")
                ]
                self.assertEqual(line.pieces[0].words, f"{name} ")
                self.assertEqual(len(marks(line)), 1)
                self.next_turn()

    def test_a_line_that_does_not_say_whom_the_damage_was_dealt_to_is_plain(self):
        """The figure is named there by name alone."""
        self.nearly_spent()
        ExpeditionFigure.objects.update(fatigue_damage=0)
        event = self.act([*A_SEVERE_CRITICAL, *DAMAGE])
        both = [(self.COLLAPSES, BAD), (self.BLEEDS, BAD)]
        self.assertEqual(self.marked_as(event, self.COLLAPSES, self.BLEEDS), both)
        told = event.payload[PAYLOAD_ENGINE]
        (damage,) = [
            one[ENGINE_PAYLOAD]
            for one in told
            if one[ENGINE_EVENT_TYPE] == BattleEvent.DAMAGE
        ]
        kept = dict(damage)
        # Other rolls than the collapse's: it came of something else.
        damage["chain"] = [*kept["chain"], 99]
        self.assertEqual(self.marked_as(event, *dict(both)), [(self.BLEEDS, BAD)])
        for target in ({}, {"target": 1}, {"target": 7}):
            with self.subTest(target=target):
                damage.clear()
                damage.update({**kept, "target": None} | target)
                self.assertEqual(self.marked_as(event, *dict(both)), [])
        # A collapse that carries no rolls, and no damage before either.
        damage.update(kept)
        for one in told:
            if one[ENGINE_PAYLOAD].get("unconscious"):
                del one[ENGINE_PAYLOAD]["chain"]
        self.assertEqual(self.marked_as(event, *dict(both)), [(self.BLEEDS, BAD)])
        for one in told:
            if one[ENGINE_EVENT_TYPE] == BattleEvent.DAMAGE:
                one[ENGINE_EVENT_TYPE] = BattleEvent.STATUS
        self.assertEqual(self.marked_as(event, *dict(both)), [])

    def test_a_weapon_whose_name_says_the_same_is_not_what_is_marked(self):
        event = self.act(A_FUMBLE_STRAINING)
        told = event.payload[PAYLOAD_ENGINE][-1]
        line = f"{told['actor']}'s Sword that breaks takes stress (once)"
        told[ENGINE_MESSAGE] = event.lines[-1] = line
        self.assertEqual(marks_of(event)[1][-1], [("takes stress", GOOD)])


class TwoShotsTest(ShotsTestCase):
    def test_each_shot_of_one_action_has_its_own_colour(self):
        self.kael_holds("longbow")
        bow = self.kael_seated().weapon
        self.kael_holds("longbow", dexterity=bow.double_shot_dex + 2)
        event = self.act(
            [*A_HIT, *DAMAGE, *A_MISS], self.at_range(self.kael_at_wolf, 6)
        )
        heading, details = marks_of(event)
        self.assertEqual(heading, [("hit", GOOD), ("miss", NEUTRAL)])
        self.assertEqual([one for line in details for one in line], heading)


class ASettingTest(DamageSetTestCase):
    def test_the_blow_under_a_setting_is_coloured_and_the_setting_is_not(self):
        setting = self.set_after(self.bitten(), 1, 0)
        self.assertEqual(setting.kind, KIND_DAMAGE_SET)
        entry = coloured_entry_of(setting)
        self.assertEqual(marks(entry.heading), [])
        self.assertEqual(marks(entry.details[0].text), [("hit", BAD)])
        self.assertEqual(marks(entry.details[0].under[0]), [("hit", BAD)])

    def test_a_collapse_the_setting_makes_is_marked_under_it(self):
        self.hurt_kael(self.kael.pools()[0] - 10, 0)
        for miss in (False, True):
            with self.subTest(miss=miss):
                setting = self.set_after(self.bitten(miss=miss), 45, 0)
                (played, *_after) = coloured_entry_of(setting).details
                self.assertEqual(
                    marks(played.under[-1]), [("collapses unconscious", BAD)]
                )
                undo.undo(self.expedition.pk, self.game_master, setting.sequence)
                self.next_turn()


class SavesAndDeathsTest(FallTestCase):
    def test_a_monster_s_save_is_marked_in_its_line_and_on_its_dice(self):
        said = words().log
        for dice, outcome, engine_s, tone in (
            (MADE, said.save_made_outcome, "clings to life", NEUTRAL),
            (FAILED, said.save_failed_outcome, "dies", GOOD),
        ):
            with self.subTest(outcome=outcome):
                self.the_wolf_dying()
                event = self.save(self.wolf_ref, dice)
                self.assertEqual(
                    marks_of(event), ([(outcome, tone)], [[(engine_s, tone)]])
                )
                # The next turn asks for another.
                self.next_turn()

    def test_a_member_s_save_is_marked_where_their_own_line_says_it(self):
        for faces, outcome, tone in (
            ((1, 1, 1), "survives this turn", GOOD),
            ((6, 6, 6), "fails, and dies", BAD),
        ):
            with self.subTest(outcome=outcome):
                self.kael_dying()
                with survival_save_showing(*faces):
                    event = self.save(self.kael_ref)
                self.assertEqual(marks_of(event), ([(outcome, tone)], []))
                self.next_turn()

    def test_a_save_s_line_from_before_549_is_marked_as_a_new_one_is(self):
        for payload, tone in (
            ({PAYLOAD_CHARACTER: 1, PAYLOAD_SAVED: False}, BAD),
            ({PAYLOAD_CHARACTER: 1, PAYLOAD_FIGURE: 2, PAYLOAD_SAVED: False}, GOOD),
        ):
            with self.subTest(payload=payload):
                event = ExpeditionEvent(
                    kind=KIND_SURVIVAL_SAVE,
                    message=(
                        "Kael: survival save, 3d6: [6, 6, 6] = 18 > 12 (CON 12): "
                        "fails, and dies"
                    ),
                    payload=payload,
                )
                self.assertEqual(marks_of(event)[0], [("fails, and dies", tone)])

    def test_a_fighter_marked_dead(self):
        said = words().log.marked_dead_outcome
        wolf = falls.mark_dead(
            self.expedition.pk, self.game_master, self.wolf_ref, "marked dead twice"
        )
        self.assertEqual(marks_of(wolf), ([(said, GOOD)], []))
        kael = mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, "a fall"
        )
        self.assertEqual(marks_of(kael), ([(said, BAD)], []))

    def test_a_name_that_says_marked_dead_is_not_what_is_marked(self):
        name = "The marked dead man"
        guard = self.a_person("guard")
        Character.objects.update(name=name)
        ExpeditionFigure.objects.update(display_name=name)
        for ref, tone in (
            (self.kael_ref, BAD),
            (figure_ref(guard.pk), GOOD),
            (self.wolf_ref, GOOD),
        ):
            with self.subTest(ref=ref):
                event = falls.mark_dead(
                    self.expedition.pk, self.game_master, ref, "marked dead twice"
                )
                self.assertTrue(event.message.startswith(name))
                before, marked, after = coloured_entry_of(event).heading.pieces
                self.assertTrue(before.words.endswith(": "))
                self.assertIn(name, before.words)
                self.assertEqual((marked.words, marked.tone), ("marked dead", tone))
                self.assertEqual(after.words, ": marked dead twice")

    def test_a_character_s_death_is_marked_however_the_site_words_a_monster_s(self):
        """Theirs is their sheet's own line, which the site's words are not
        in."""
        guard = self.a_person("guard")
        said = words()
        reworded = replace(
            said,
            log=replace(
                said.log, marked_dead="slain by {cause}", marked_dead_outcome="slain"
            ),
        )
        with override_settings(EXPEDITIONS_WORDING=reworded):
            for ref, outcome, tone in (
                (self.kael_ref, MARKED_DEAD, BAD),
                (figure_ref(guard.pk), MARKED_DEAD, GOOD),
                (self.wolf_ref, "slain", GOOD),
            ):
                with self.subTest(ref=ref):
                    event = falls.mark_dead(
                        self.expedition.pk, self.game_master, ref, "a fall"
                    )
                    self.assertEqual(marks_of(event)[0], [(outcome, tone)])


class ChecksTest(CheckedDays):
    """A day's encounter checks: bad where something was met."""

    def days_of(self, wanted, count: int = 1):
        seed = seed_showing(count, wanted)
        with pinned_dice(seed):
            event = day_count.set_days(
                self.expedition.pk, self.game_master, count, **self.shown()
            )
        assert event is not None
        return event, [one.met is not None for one in days_rolled(seed, count)]

    def assert_marked(self, event: ExpeditionEvent, met: list[bool]) -> None:
        said = words().day_encounters
        heading, details = marks_of(event)
        self.assertEqual(heading, [])
        self.assertEqual(
            details,
            [
                [(said.encounter_outcome, BAD)]
                if meets
                else [(said.none_outcome, NEUTRAL)]
                for meets in met
            ],
        )

    def test_each_check_is_marked_as_it_came_out_and_not_where_it_says_the_odds(self):
        for wanted in (nothing_met, met_by_day_only, met_by_day_and_followed_up):
            with self.subTest(wanted=wanted.__name__):
                type(self.expedition).objects.filter(pk=self.expedition.pk).update(
                    days_in_wilderness=0
                )
                event, met = self.days_of(wanted)
                self.assert_marked(event, met)
                for detail in coloured_entry_of(event).details:
                    before, marked, after = detail.text.pieces
                    self.assertTrue(before.words.endswith(", "))
                    self.assertTrue(after.words.startswith(" ("))
                # As it was kept before #551, without the key: the same.
                del event.payload[day_count.PAYLOAD_MET]
                self.assert_marked(event, met)

    def test_follow_ups_an_older_line_cannot_tell_apart_are_plain(self):
        """Two follow-ups and one of them met: which is not kept."""
        by_day, in_the_evening, follow_up = (
            {"purpose": purpose} for purpose in day_count.CHECK_PURPOSES.values()
        )
        event = ExpeditionEvent(
            kind=KIND_DAYS,
            message="Days",
            lines=["1, an encounter"] * 4,
            payload={
                encounters.PAYLOAD_ROLLS: [
                    by_day,
                    follow_up,
                    in_the_evening,
                    follow_up,
                ],
                day_count.PAYLOAD_STOOD: [1, 2, 3],
            },
        )
        self.assertEqual(day_count.checks_met(event), (True, None, True, None))
        self.assertEqual(
            [bool(line) for line in marks_of(event)[1]], [True, False, True, False]
        )

    def test_a_line_that_checked_nothing_is_plain(self):
        event = ExpeditionEvent(
            kind=KIND_DAYS, message="Days", lines=["no encounter check"], payload={}
        )
        self.assertEqual(marks_of(event), ([], [[]]))


class TheWordsTest(SimpleTestCase):
    """The words the log looks for stand in the sentences it looks in, in the
    words the site is running with: reworded apart, a line loses its colour."""

    def test_each_outcome_s_words_are_in_its_sentence(self):
        log, checks = words().log, words().day_encounters
        for outcome, sentence in (
            (log.save_made_outcome, log.save_made),
            (log.save_failed_outcome, log.save_failed),
            (log.marked_dead_outcome, log.marked_dead),
            (checks.encounter_outcome, checks.log_encounter),
            (checks.none_outcome, checks.log_none),
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(outcome, sentence)

    def test_a_character_s_words_for_a_death_are_in_their_sheet_s_line(self):
        self.assertTrue(
            apply_death(Character(is_alive=True), "a fall").startswith(MARKED_DEAD)
        )


class DrawnTest(SimpleTestCase):
    def test_a_line_s_words_are_escaped_marked_or_not(self):
        event = blow("miss", MONSTER, MEMBER)
        for told in event.payload[PAYLOAD_ENGINE]:
            told[ENGINE_MESSAGE] = told[ENGINE_MESSAGE].replace("Headless", "<b>")
        event.lines = [told[ENGINE_MESSAGE] for told in event.payload[PAYLOAD_ENGINE]]
        entry: LogEntry[Coloured] = coloured_entry_of(event)
        plain = entry_of(event).heading
        self.assertEqual(outcomes_coloured(plain), escape(plain))
        self.assertEqual(
            outcomes_coloured(entry.heading),
            escape(plain.removesuffix("miss"))
            + '<span class="expedition-outcome is-neutral">miss</span>',
        )

    def test_undone_is_read_off_the_line(self):
        event = blow("hit", MONSTER, MEMBER)
        event.undone_at = timezone.now()
        self.assertEqual(marks_of(event), ([], [[]]))
