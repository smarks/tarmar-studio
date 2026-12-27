"""Setting the damage of a blow by hand (tarmar-studio #427, slice 4).

The Game Master's override of what a blow resolved on the workbench did to
its target: the action played again from before the blow with its own dice
and the loss he set, both seats settled from what the blow had left. These
tests hold the record to the set loss and the engine's own reading of it
(down or up, a save owed), the playing again to one write of the pools, one
unconsciousness check and at most one interruption roll, the refusals to the
words shown beside the control, and Undo to putting back what the blow, or
the setting before, left.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from unittest import TestCase, mock

from django.db.backends.base.operations import BaseDatabaseOperations
from django.utils.html import escape
from tarmar_engine.state import CombatantState

from battle.models import BattleEvent
from battle.profiles import tarmar_engine_profile
from characters import services as character_services
from characters.models import MAX_INT_FIELD_VALUE, Character
from common.rolling import RollRecord
from expeditions import combat, damage_set, encounters, falls, undo, workbench
from expeditions.combat import (
    ATTACKER_ID,
    LET_GO_ATTACKER,
    LET_GO_TARGET,
    TARGET_ID,
)
from expeditions.dice import HeldDice, HeldDie, KeptRoll, MatchedDice
from expeditions.encounters import PAYLOAD_ENCOUNTER
from expeditions.log_entries import Detail, entry_of
from expeditions.models import (
    ARC_FRONT,
    KIND_ACTION,
    KIND_DAMAGE_SET,
    KIND_DICE_LET_GO,
    KIND_DICE_SET_ASIDE,
    KIND_ENCOUNTER_CLEARED,
    KIND_FIGHT_CLOSED,
    KIND_READIED,
    KIND_TURN,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.resolve import (
    BODY_LOST,
    FATIGUE_LOST,
    PAYLOAD_AIMED,
    PAYLOAD_ENGINE,
    PAYLOAD_PAIRING,
    PAYLOAD_SEATS,
    ROLLS,
    SEAT,
)
from expeditions.seating import PRONE, SEAT_ID, TURN_TABLE_STATES, save_due, seated
from expeditions.services import (
    PAYLOAD_CLOSED,
    POOL_DAMAGE_FIELDS,
    ExpeditionRefusal,
    MovedOn,
    Unchanged,
)
from expeditions.table import (
    ENGINE_EVENT_TYPE,
    ENGINE_MESSAGE,
    ENGINE_PAYLOAD,
    HAND_TO_HAND,
    TableRunner,
    lay_out,
)
from expeditions.wording import words

from .test_encounter_views import found
from .test_held_dice import HeldDicePanelTestCase
from .test_refine import form_fields
from .test_resolve import Named
from .test_workbench_resolve import DAMAGE_FACE, ResolveTestCase

#: What the wolf's bite does with each damage die a 3: 1d6+1.
BITE = DAMAGE_FACE + 1
#: A stand-in for a craft's interruption roll, which no fighter on the test
#: table makes: the dice and purpose are the test's own, and the face it
#: shows when the resolving's dice are named.
STAND_IN_ROLL = "1d10"
STAND_IN_PURPOSE = "stand_in"
STAND_IN_FACE = 4
#: The kinds of target, by the record that keeps their wounds.
KINDS_OF_TARGET = ("monster", "person", "member")


@contextmanager
def a_craft_standing(*, setting_only: bool = False) -> Iterator[None]:
    """Kael with a craft standing on every table an action is played on, or
    on the setting's alone; its interruption roll, when damage lands on
    him, a stand-in die thrown on the runner's dice and nothing more."""
    laid = TableRunner.__init__

    def init(runner: TableRunner, state: Any, *args: Any, **kwargs: Any) -> None:
        laid(runner, state, *args, **kwargs)
        if not setting_only or isinstance(runner, damage_set.SetDamageRunner):
            state.by_id(TARGET_ID).crafting = mock.sentinel.craft

    def interruption(runner: TableRunner, combatant: Any, chain: Any) -> None:
        runner.roller.roll(STAND_IN_ROLL, purpose=STAND_IN_PURPOSE)

    with (
        mock.patch.object(TableRunner, "__init__", init),
        mock.patch.object(TableRunner, "_interruption_roll", interruption),
    ):
        yield


class DamageSetTestCase(ResolveTestCase):
    """The wolf's bite on Kael, resolved on the workbench."""

    def bitten(self, *, miss: bool = False) -> ExpeditionEvent:
        """Resolve the wolf's bite on Kael: a hit, or a miss by one."""
        self.chosen()
        hit = self.hit()
        dice = Named((hit - 1,)) if miss else Named((hit,), (DAMAGE_FACE,))
        return self.resolve_now(dice)

    def setting(self, action: ExpeditionEvent) -> damage_set.Setting:
        self.expedition.refresh_from_db()
        return damage_set.setting(self.expedition, action)

    def set(
        self, action: ExpeditionEvent, fatigue: Any, body: Any, **kwargs: Any
    ) -> ExpeditionEvent:
        """Set the damage to another loss: the line it writes."""
        line = self.press(action, fatigue, body, **kwargs)
        assert isinstance(line, ExpeditionEvent)
        return line

    def press(
        self, action: ExpeditionEvent, fatigue: Any, body: Any, **kwargs: Any
    ) -> ExpeditionEvent | Unchanged:
        return damage_set.set_damage(
            self.expedition.pk,
            self.game_master,
            action.sequence,
            self.setting(action).seen,
            fatigue,
            body,
            **kwargs,
        )

    def kael_pools(self) -> tuple[int, int]:
        kael = Character.objects.get(pk=self.kael.pk)
        assert kael.current_fatigue is not None and kael.current_body is not None
        return kael.current_fatigue, kael.current_body

    def kael_seated(self):
        return seated(Seat.objects.get(member=self.kael), TARGET_ID)

    def hurt_kael(self, fatigue: int, body: int) -> None:
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=fatigue, body_damage=body
        )

    def refused_alike(self, action: ExpeditionEvent, reason: str) -> None:
        """The control shows the reason, and a press is refused in it with
        nothing written."""
        self.assertEqual(self.setting(action).why_not, reason)
        kinds = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.set(action, 1, 0)
        self.assertEqual(str(refused.exception), reason)
        self.assertEqual(self.kinds(), kinds)


class SetTheLossTest(DamageSetTestCase):
    def test_a_character_s_loss_set_down_writes_the_set_loss_from_before_the_blow(
        self,
    ):
        before = self.kael_pools()
        action = self.bitten()
        self.assertEqual(self.kael_pools(), (before[0] - BITE, before[1]))
        shown = self.setting(action)
        self.assertEqual((shown.fatigue, shown.body, shown.why_not), (BITE, 0, ""))
        line = self.set(action, 1, 0)
        self.assertEqual(line.kind, KIND_DAMAGE_SET)
        self.assertEqual(self.kael_pools(), (before[0] - 1, before[1]))
        self.assertEqual(
            line.message,
            words().log.damage_set.format(
                attacker=self.wolf.display_name,
                target="Kael",
                fatigue=1,
                body=0,
                rules_fatigue=BITE,
                rules_body=0,
                replaces="",
            ),
        )
        # Its dice are the blow's own, none thrown afresh.
        self.assertEqual(
            [roll["faces"] for roll in line.payload[ROLLS]],
            [roll["faces"] for roll in action.payload[ROLLS]],
        )
        self.assertFalse(any(roll[damage_set.ROLL_NEW] for roll in line.payload[ROLLS]))

    def test_a_monster_s_loss_set_up_and_its_outcome_shown(self):
        self.kael_at_the_wolf()
        read = self.read()
        letter = self.the_attack(read).letter
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter)
        self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        action = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        rules = action.payload[PAYLOAD_SEATS][1]
        self.set(action, rules[FATIGUE_LOST] + 2, 1)
        wolf = ExpeditionFigure.objects.get(pk=self.wolf.pk)
        self.assertEqual(
            (wolf.fatigue_damage, wolf.body_damage),
            (rules[FATIGUE_LOST] + 2, 1),
        )
        outcome = self.read().last_blow
        assert outcome is not None and outcome.setting is not None
        self.assertEqual(
            outcome.losses,
            (
                words().workbench.outcome_took.format(
                    name=self.wolf.display_name,
                    fatigue=rules[FATIGUE_LOST] + 2,
                    body=1,
                ),
            ),
        )
        self.assertEqual(outcome.setting.fatigue, rules[FATIGUE_LOST] + 2)
        self.assertIn(
            words().log.damage_set_line.format(
                name=self.wolf.display_name,
                fatigue=rules[FATIGUE_LOST] + 2,
                body=1,
            ),
            # Under the blow played again, which is under the setting (#521).
            outcome.entry.details[0].under,
        )

    def test_a_drop_the_rules_made_is_taken_away(self):
        """Kael left two Fatigue: the rules' bite drops him; set to one, he
        stays up and owes no save."""
        self.hurt_kael(self.kael_seated_max_fatigue() - BITE + 2, 0)
        action = self.bitten()
        self.assertFalse(self.kael_seated().conscious)
        self.set(action, 1, 0)
        kael = self.kael_seated()
        self.assertTrue(kael.conscious)
        self.assertFalse(kael.prone)
        self.assertFalse(save_due(kael))
        self.assertNotIn(PRONE, Seat.objects.get(member=self.kael).table_state)

    def kael_seated_max_fatigue(self) -> int:
        return seated(Seat(expedition=self.expedition, member=self.kael), 1).max_fatigue

    def test_a_drop_the_rules_did_not_make_is_made_and_owes_its_save(self):
        self.hurt_kael(self.kael_seated_max_fatigue() - 10, 0)
        action = self.bitten()
        self.assertTrue(self.kael_seated().conscious)
        # Ten Fatigue before the blow; forty-five takes it past half its
        # pool below nothing, where the engine asks a save.
        line = self.set(action, 45, 0)
        kael = self.kael_seated()
        self.assertFalse(kael.conscious)
        self.assertTrue(save_due(kael))
        # The engine's own fall, among the lines.
        statuses = [
            event
            for event in line.payload[PAYLOAD_ENGINE]
            if (event[ENGINE_PAYLOAD] or {}).get("unconscious")
        ]
        self.assertEqual(len(statuses), 1)
        # And it goes again with the setting's undo.
        self.undo_last()
        kael = self.kael_seated()
        self.assertTrue(kael.conscious)
        self.assertFalse(save_due(kael))

    def test_each_shape_of_loss_is_one_write_one_check_and_its_own_line(self):
        for fatigue, body in ((3, 0), (0, 3), (2, 2), (5, 1)):
            with self.subTest(fatigue=fatigue, body=body):
                self.hurt_kael(0, 0)
                before = self.kael_pools()
                action = self.bitten()
                # The checks the setting itself asks, told apart from those
                # the engine asks of everyone in the course of an action.
                checks: list[int] = []
                writes: list[int] = []
                writing_now: list[bool] = []
                checking = TableRunner.check_unconsciousness
                writing = damage_set.SetDamageRunner.set_the_loss

                def check(
                    runner,
                    figure,
                    chain,
                    checking=checking,
                    checks=checks,
                    writing_now=writing_now,
                ):
                    if writing_now:
                        checks.append(figure.combatant_id)
                    return checking(runner, figure, chain)

                def write(
                    runner,
                    attacker,
                    figure,
                    chain,
                    writing=writing,
                    writes=writes,
                    writing_now=writing_now,
                ):
                    writes.append(figure.combatant_id)
                    writing_now.append(True)
                    try:
                        return writing(runner, attacker, figure, chain)
                    finally:
                        writing_now.clear()

                with (
                    mock.patch.object(TableRunner, "check_unconsciousness", check),
                    mock.patch.object(
                        damage_set.SetDamageRunner, "set_the_loss", write
                    ),
                ):
                    line = self.set(action, fatigue, body)
                self.assertEqual(writes, [TARGET_ID])
                self.assertEqual(checks, [TARGET_ID])
                self.assertEqual(
                    self.kael_pools(), (before[0] - fatigue, before[1] - body)
                )
                damage_lines = [
                    event[ENGINE_MESSAGE]
                    for event in line.payload[PAYLOAD_ENGINE]
                    if event[ENGINE_EVENT_TYPE] == BattleEvent.DAMAGE
                ]
                # Its own sentence, and no armour's word from the rules.
                self.assertEqual(
                    damage_lines,
                    [
                        words().log.damage_set_line.format(
                            name="Kael", fatigue=fatigue, body=body
                        )
                    ],
                )
                rules_line = next(
                    event[ENGINE_MESSAGE]
                    for event in action.payload[PAYLOAD_ENGINE]
                    if event[ENGINE_EVENT_TYPE] == BattleEvent.DAMAGE
                )
                self.assertNotIn(rules_line, line.lines)
                self.undo_last()
                self.undo_last()
                self.next_turn()

    def test_a_miss_set_to_hurt_writes_the_loss_after_the_action(self):
        """No blow reached Kael: the loss is written once, after the action,
        and the fight it opens goes with its undo."""
        before = self.kael_pools()
        action = self.bitten(miss=True)
        self.assertEqual(self.kael_pools(), before)
        self.assertIsNone(Seat.objects.get(member=self.kael).started_pools)
        line = self.set(action, 3, 0)
        self.assertEqual(self.kael_pools(), (before[0] - 3, before[1]))
        self.assertEqual(
            line.lines[-1],
            words().log.damage_set_line.format(name="Kael", fatigue=3, body=0),
        )
        self.assertIsNotNone(Seat.objects.get(member=self.kael).started_pools)
        self.undo_last()
        self.assertEqual(self.kael_pools(), before)
        self.assertIsNone(Seat.objects.get(member=self.kael).started_pools)

    def test_a_blow_set_to_nothing_closes_the_fight_it_opened_until_undone(self):
        action = self.bitten()
        opened = Seat.objects.get(member=self.kael).started_pools
        self.assertIsNotNone(opened)
        self.set(action, 0, 0)
        self.assertIsNone(Seat.objects.get(member=self.kael).started_pools)
        self.undo_last()
        self.assertEqual(Seat.objects.get(member=self.kael).started_pools, opened)


class AFelledFighterKeepsTheOutcomeTest(DamageSetTestCase):
    """A blow that fells its target, or leaves its actor unable to act,
    keeps its written outcome and the control that sets its damage above
    the choices, while the workbench moves on to the next actor (issue
    #520): that is the control's main reason."""

    def felled(self) -> ExpeditionEvent:
        """The wolf's bite on Kael, two Fatigue left to him: it fells him."""
        self.hurt_kael(self.kael_max_fatigue() - BITE + 2, 0)
        action = self.bitten()
        self.assertFalse(self.kael_seated().conscious)
        return action

    def kael_max_fatigue(self) -> int:
        return seated(Seat(expedition=self.expedition, member=self.kael), 1).max_fatigue

    def kept(
        self, read: workbench.WorkbenchReading, action: ExpeditionEvent
    ) -> damage_set.Setting:
        """The outcome written for the blow, as its damage now stands, kept
        as the last blow; its control as the damage setting reads it."""
        outcome = read.last_blow
        assert outcome is not None and outcome.setting is not None
        self.assertTrue(outcome.written)
        standing = damage_set.standing_on(self.expedition, action)
        self.assertEqual(outcome.entry, entry_of(standing))
        self.assertEqual(outcome.setting, self.setting(action))
        return outcome.setting

    def kael_entry(self, read: workbench.WorkbenchReading) -> workbench.Choice:
        return next(choice for choice in read.actors if choice.ref == self.kael_ref)

    def test_a_felling_blow_keeps_its_outcome_and_an_enabled_setting(self):
        action = self.felled()
        read = self.read()
        setting = self.kept(read, action)
        self.assertEqual((setting.why_not, setting.fatigue), ("", BITE))
        # The workbench has moved on past Kael, who cannot act: down, his
        # entry in Select actor says so.
        self.assertNotIn(read.actor, ("", self.wolf_ref, self.kael_ref))
        self.assertEqual(read.target, "")
        self.assertEqual(
            self.kael_entry(read).why_not,
            words().combat_panel.is_down.format(name="Kael"),
        )

    def test_setting_it_lower_brings_the_target_back_up_able_to_act(self):
        action = self.felled()
        self.set(action, 1, 0)
        self.assertTrue(self.kael_seated().conscious)
        read = self.read()
        setting = self.kept(read, action)
        self.assertEqual((setting.fatigue, setting.why_not), (1, ""))
        self.assertEqual(self.kael_entry(read).why_not, "")
        # Wherever in the order the workbench moved on to, Kael, who has
        # not acted, is the next actor again: Next actor goes round to him.
        self.assertNotEqual(read.actor, self.kael_ref)
        self.assertEqual(read.next_actor, self.kael_ref)
        read = workbench.next_actor(self.expedition.pk, self.game_master, read.mark)
        self.assertEqual((read.actor, read.target), (self.kael_ref, ""))

    def test_an_actor_who_can_no_longer_act_keeps_the_outcome(self):
        """The wolf felled by hand after its bite: the bite's outcome stays,
        its control off with the reason the setting gives, until the line
        that felled the wolf is undone. That undo takes back the pools, not
        the blow, so the workbench stays where it moved on to."""
        action = self.bitten()
        moved_to = self.read().actor
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=0
        )
        setting = self.kept(self.read(), action)
        self.assertEqual(
            setting.why_not,
            words().refusals.damage_set_later.format(
                attacker=self.wolf.display_name, target="Kael"
            ),
        )
        self.undo_last()
        read = self.read()
        self.assertEqual(self.kept(read, action).why_not, "")
        self.assertEqual(read.actor, moved_to)

    def test_a_target_dead_since_shows_the_control_off_with_its_reason(self):
        """Dead, not unconscious: a death stands, so the setting refuses,
        and the control is drawn off with that reason in place, never
        enabled and then refused."""
        action = self.felled()
        falls.mark_dead(self.expedition.pk, self.game_master, self.kael_ref, "a fall")
        read = self.read()
        setting = self.kept(read, action)
        self.assertEqual(
            setting.why_not, words().refusals.damage_set_dead.format(name="Kael")
        )
        self.assertEqual(
            self.kael_entry(read).why_not,
            words().combat_panel.is_dead.format(name="Kael"),
        )
        self.refused_alike(action, setting.why_not)


class SecondSettingTest(DamageSetTestCase):
    def test_a_second_setting_corrects_the_blow_and_each_undo_steps_back(self):
        before = self.kael_pools()
        action = self.bitten()
        first = self.set(action, 1, 0)
        second = self.set(action, 6, 2)
        self.assertEqual(self.kael_pools(), (before[0] - 6, before[1] - 2))
        self.assertEqual(second.payload[damage_set.PAYLOAD_REPLACES], first.sequence)
        self.assertTrue(
            second.message.endswith(
                words().log.damage_set_replaces.format(fatigue=1, body=0)
            )
        )
        self.assertEqual(
            second.payload[damage_set.PAYLOAD_RULES_LOSS],
            {damage_set.LOSS_FATIGUE: BITE, damage_set.LOSS_BODY: 0},
        )
        self.assertEqual(self.shown_undo(), second.sequence)
        self.undo_last()
        self.assertEqual(self.kael_pools(), (before[0] - 1, before[1]))
        self.assertEqual(self.setting(action).seen, first.sequence)
        self.undo_last()
        self.assertEqual(self.kael_pools(), (before[0] - BITE, before[1]))
        self.assertEqual(self.setting(action).seen, action.sequence)

    def test_a_page_showing_the_blow_before_another_setting_is_refused(self):
        action = self.bitten()
        seen = self.setting(action).seen
        self.set(action, 1, 0)
        kinds = self.kinds()
        with self.assertRaises(MovedOn):
            damage_set.set_damage(
                self.expedition.pk, self.game_master, action.sequence, seen, 2, 0
            )
        self.assertEqual(self.kinds(), kinds)

    def test_an_action_undone_cannot_be_set(self):
        action = self.bitten()
        seen = self.setting(action).seen
        self.undo_last()
        with self.assertRaises(ExpeditionRefusal) as refused:
            damage_set.set_damage(
                self.expedition.pk, self.game_master, action.sequence, seen, 2, 0
            )
        self.assertEqual(str(refused.exception), words().refusals.damage_set_moved_on)


class AmountTest(DamageSetTestCase):
    def test_what_is_no_whole_number_from_nothing_up_is_refused(self):
        action = self.bitten()
        kinds, pools = self.kinds(), self.kael_pools()
        for wrong in (-1, True, "3", "", None, 1.5, 2.0):
            for fatigue, body in ((wrong, 0), (0, wrong)):
                with self.subTest(fatigue=fatigue, body=body):
                    with self.assertRaises(ExpeditionRefusal) as refused:
                        self.set(action, fatigue, body)
                    self.assertEqual(
                        str(refused.exception), words().refusals.damage_set_amount
                    )
        self.assertEqual((self.kinds(), self.kael_pools()), (kinds, pools))

    def test_the_loss_it_takes_now_changes_nothing_and_is_said(self):
        """Issue #553: an answer, not a refusal, and no line, for the blow as
        the rules left it and as an earlier setting did."""
        action = self.bitten()
        self.assert_unchanged(action, BITE)
        self.set(action, 1, 0)
        self.assert_unchanged(action, 1)

    def assert_unchanged(self, action: ExpeditionEvent, loss: int) -> None:
        kinds, pools = self.kinds(), self.kael_pools()
        said = words().workbench.set_same.format(target="Kael", fatigue=loss, body=0)
        self.assertEqual(self.press(action, loss, 0), Unchanged(said))
        self.assertEqual((self.kinds(), self.kael_pools()), (kinds, pools))


@dataclass(frozen=True)
class Struck:
    """A blow resolved on one kind of target.

    Attributes:
        action: The blow's line.
        ref: How the page names the target.
        record: The row that keeps the target's wounds.
        before: The target seated as it stood before the blow.
        most: The most damage the record's columns hold.
    """

    action: ExpeditionEvent
    ref: str
    record: Character | ExpeditionFigure
    before: CombatantState
    most: int


class PastTheWholePoolTest(DamageSetTestCase):
    """No rule bounds the loss set (issue #552): past the target's whole
    pools it is written, read and taken back exactly, on each record that
    keeps wounds: a monster's figure, a person's character and a party
    member's. What the record's column can hold is the one bound."""

    def struck(self, kind: str) -> Struck:
        """A blow on one kind of target, already carrying a wound, so a
        loss is seen to add to what was there."""
        figure = None
        if kind == "monster":
            actor, ref, figure = self.kael_ref, self.wolf_ref, self.wolf
        elif kind == "person":
            figure = self.a_person("guard")
            actor, ref = self.wolf_ref, combat.figure_ref(figure.pk)
        else:
            actor, ref = self.wolf_ref, self.kael_ref
        record = figure.character or figure if figure is not None else self.kael
        record.fatigue_damage, record.body_damage = 2, 1
        self.keep_a_save(record)
        before = seated(
            Seat(
                expedition=self.expedition,
                figure=figure,
                member=self.kael if figure is None else None,
            ),
            TARGET_ID,
        )
        self.choose(actor=actor)
        letter = self.the_attack(self.choose(actor=actor, target=ref)).letter
        self.choose(actor=actor, target=ref, letter=letter)
        self.choose(
            actor=actor, target=ref, letter=letter, response=workbench.RESPONSE_NONE
        )
        action = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        return Struck(
            action=action,
            ref=ref,
            record=record,
            before=before,
            most=(
                MAX_INT_FIELD_VALUE
                if isinstance(record, ExpeditionFigure)
                else character_services.MAX_POOL_DAMAGE
            ),
        )

    def damage(self, struck: Struck) -> tuple[int, int]:
        struck.record.refresh_from_db()
        return struck.record.fatigue_damage, struck.record.body_damage

    def seat_kept(self, struck: Struck) -> dict[str, Any]:
        """The target's seat, every column of it."""
        return Seat.objects.filter(
            pk=struck.action.payload[PAYLOAD_SEATS][1][SEAT]
        ).values()[0]

    def card(self, struck: Struck) -> combat.FighterCard:
        self.expedition.refresh_from_db()
        table = combat.combat_table(self.expedition)
        return next(
            card for card in (*table.party, *table.others) if card.ref == struck.ref
        )

    def by_the_engine(self, struck: Struck, loss: int) -> CombatantState:
        """The target after the engine's own blow of that size, to both
        pools, on it as it stood before."""
        attacker = seated(
            Seat(expedition=self.expedition, member=self.mira), ATTACKER_ID
        )
        laid = lay_out(attacker, struck.before, arc=ARC_FRONT, distance=HAND_TO_HAND)
        TableRunner(
            laid.state,
            HeldDice([]),
            lambda _event: None,
            tarmar_engine_profile(),
            modifier=0,
        ).apply_damage(
            attacker, struck.before, loss, raw=loss, reaches_body=True, chain=[1]
        )
        return struck.before

    def keep_a_save(self, record: Character | ExpeditionFigure) -> None:
        """Save a record with a survival save made at the pools it has."""
        if isinstance(record, ExpeditionFigure):
            pools = record.pools
        else:
            assert record.condition is not None
            pools = record.condition.pools
        character_services.keep_survival_save(record, pools)
        record.save()

    def last_save(self, struck: Struck) -> character_services.LastSave:
        struck.record.refresh_from_db()
        return character_services.last_save_of(struck.record)

    def test_a_blow_set_to_nothing_or_undone_gives_the_last_save_back(self):
        """Putting a blow right is no event: the save made at the pools it
        found stands again (expeditions.falls.saves_owed)."""
        none = character_services.LastSave("", None)
        for kind in KINDS_OF_TARGET:
            with self.subTest(kind=kind):
                struck = self.struck(kind)
                self.assertEqual(self.last_save(struck), none)
                self.set(struck.action, 0, 0)
                found_at = self.last_save(struck)
                self.assertTrue(found_at.pools)
                self.set(struck.action, BITE + 1, 0)
                self.assertEqual(self.last_save(struck), none)
                self.undo_last()
                self.assertEqual(self.last_save(struck), found_at)
                self.undo_last()
                self.assertEqual(self.last_save(struck), none)
                self.undo_last()
                self.assertEqual(self.last_save(struck), found_at)
                self.next_turn()

    def test_a_loss_past_both_pools_is_what_a_blow_of_that_size_gives(self):
        for kind in KINDS_OF_TARGET:
            with self.subTest(kind=kind):
                struck = self.struck(kind)
                left, seat_left = self.damage(struck), self.seat_kept(struck)
                whole = max(struck.before.max_fatigue, struck.before.max_body)
                loss = whole * 3
                line = self.set(struck.action, loss, loss)
                # Added to the wounds it carried, none of it cut.
                self.assertEqual(self.damage(struck), (loss + 2, loss + 1))
                part = line.payload[PAYLOAD_SEATS][1]
                rules = struck.action.payload[PAYLOAD_SEATS][1]
                self.assertEqual(
                    (part[FATIGUE_LOST], part[BODY_LOST]),
                    (loss - rules[FATIGUE_LOST], loss - rules[BODY_LOST]),
                )
                # As the engine leaves one its own blow of that size struck.
                engine_s = self.by_the_engine(struck, loss)
                card = self.card(struck)
                assert card.figure is not None
                for name in ("fatigue", "body", "alive", "conscious", "prone"):
                    self.assertEqual(
                        getattr(card.figure, name), getattr(engine_s, name), name
                    )
                self.assertFalse(card.figure.conscious)
                self.assertTrue(save_due(engine_s))
                self.assertIn(card.ref, self.saves_shown())
                penalty = tarmar_engine_profile().reactions.survival_save_penalty
                self.assertEqual(penalty(card.figure), penalty(engine_s))
                self.assertGreater(penalty(engine_s) or 0, 0)
                # The log says the loss set.
                self.assertIn(
                    words().log.damage_set_line.format(
                        name=struck.before.name, fatigue=loss, body=loss
                    ),
                    line.lines,
                )
                # A second setting corrects it from before the blow; each
                # undo puts back exactly what was there.
                set_once = self.damage(struck), self.seat_kept(struck)
                self.set(struck.action, 1, loss * 2)
                self.assertEqual(self.damage(struck), (1 + 2, loss * 2 + 1))
                self.undo_last()
                self.assertEqual(
                    (self.damage(struck), self.seat_kept(struck)), set_once
                )
                self.undo_last()
                self.assertEqual(self.damage(struck), left)
                self.assertEqual(self.seat_kept(struck), seat_left)
                self.undo_last()
                self.assertEqual(self.damage(struck), (2, 1))
                self.next_turn()

    def test_the_most_the_record_holds_is_set_and_one_more_is_refused(self):
        """The wounds carried before the blow count: the loss and they
        together must fit the column."""
        for kind in KINDS_OF_TARGET:
            with self.subTest(kind=kind):
                struck = self.struck(kind)
                left, kinds = self.damage(struck), self.kinds()
                fatigue, body = struck.most - 2, struck.most - 1
                for past in ((fatigue + 1, 0), (0, body + 1), (10**18, 10**18)):
                    with self.assertRaises(ExpeditionRefusal) as refused:
                        self.set(struck.action, *past)
                    self.assertEqual(
                        str(refused.exception),
                        words().refusals.damage_set_past_record.format(
                            target=struck.before.name
                        ),
                    )
                self.assertEqual((self.damage(struck), self.kinds()), (left, kinds))
                self.set(struck.action, fatigue, body)
                self.assertEqual(self.damage(struck), (struck.most, struck.most))
                self.undo_last()
                self.assertEqual(self.damage(struck), left)
                self.undo_last()
                self.next_turn()

    def test_the_bound_is_the_column_s_on_the_production_database(self):
        """SQLite stores more than the column's type says, so the bound is
        held to Django's own table of what each type holds."""
        ranges = BaseDatabaseOperations.integer_field_ranges
        for model, most in (
            (ExpeditionFigure, MAX_INT_FIELD_VALUE),
            (Character, character_services.MAX_POOL_DAMAGE),
        ):
            for column in POOL_DAMAGE_FIELDS:
                with self.subTest(model=model.__name__, column=column):
                    field = model._meta.get_field(column)
                    self.assertEqual(ranges[field.get_internal_type()][1], most)


class RefusedTest(DamageSetTestCase):
    def names(self) -> dict[str, str]:
        return {"attacker": self.wolf.display_name, "target": "Kael"}

    def test_after_a_death_of_either(self):
        action = self.bitten()
        falls.mark_dead(self.expedition.pk, self.game_master, self.wolf_ref, "a fall")
        self.refused_alike(
            action,
            words().refusals.damage_set_dead.format(name=self.wolf.display_name),
        )

    def test_after_a_later_line_on_either_fighter_until_it_is_undone(self):
        action = self.bitten()
        later = words().refusals.damage_set_later.format(**self.names())
        # On the wolf, the attacker: its pools set by hand.
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=1
        )
        self.refused_alike(action, later)
        self.undo_last()
        self.assertEqual(self.setting(action).why_not, "")
        # On Kael, the target: a stance taken by hand.
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, PRONE, True
        )
        self.refused_alike(action, later)

    def test_a_later_line_on_someone_else_does_not_stand_in_the_way(self):
        action = self.bitten()
        combat.set_stance(
            self.expedition.pk, self.game_master, self.mira_ref, PRONE, True
        )
        self.assertEqual(self.setting(action).why_not, "")

    def test_a_shared_blow(self):
        action = self.bitten()
        engine = list(action.payload[PAYLOAD_ENGINE])
        hit = next(
            index
            for index, event in enumerate(engine)
            if event[ENGINE_EVENT_TYPE] == BattleEvent.DAMAGE
        )
        engine[hit] = {
            **engine[hit],
            ENGINE_PAYLOAD: {
                **engine[hit][ENGINE_PAYLOAD],
                damage_set.SHARE_DIVISOR: 2,
            },
        }
        ExpeditionEvent.objects.filter(pk=action.pk).update(
            payload={**action.payload, PAYLOAD_ENGINE: engine}
        )
        action.refresh_from_db()
        self.refused_alike(action, words().refusals.damage_set_shared)

    def test_a_seat_holding_other_than_the_blow_left(self):
        action = self.bitten()
        Seat.objects.filter(member=self.kael).update(table_state={PRONE: True})
        self.refused_alike(
            action, words().refusals.damage_set_changed.format(**self.names())
        )

    def test_the_two_parted(self):
        action = self.bitten()
        combat.unpair(self.expedition.pk, self.game_master, self.pairing().pk)
        self.refused_alike(
            action, words().refusals.damage_set_parted.format(**self.names())
        )

    def test_a_blow_that_no_longer_plays_out_as_it_did(self):
        """The pair's modifier changed since: the blow played again with its
        own dice reads otherwise than its line."""
        action = self.bitten()
        Pairing.objects.filter(pk=self.pairing().pk).update(modifier=5)
        self.refused_alike(action, words().refusals.damage_set_replay)

    def test_an_action_aimed_at_nobody(self):
        action = self.bitten()
        ExpeditionEvent.objects.filter(pk=action.pk).update(
            payload={**action.payload, "letter": self.defend_letter()}
        )
        action.refresh_from_db()
        self.refused_alike(action, words().refusals.damage_set_not_aimed)

    def test_a_character_now_on_a_live_board(self):
        action = self.bitten()
        with mock.patch.object(
            character_services, "seated_in_a_live_fight", return_value=True
        ):
            self.refused_alike(
                action, words().refusals.in_a_live_fight.format(name="Kael")
            )

    def test_a_blow_of_a_turn_before(self):
        action = self.bitten()
        self.next_turn()
        self.refused_alike(action, words().refusals.damage_set_turn_passed)

    def rewritten(self, action: ExpeditionEvent, **payload: Any) -> None:
        """The action's line with some of what it keeps written otherwise."""
        ExpeditionEvent.objects.filter(pk=action.pk).update(
            payload={**action.payload, **payload}
        )
        action.refresh_from_db()

    def test_a_seat_gone_with_no_line_saying_so(self):
        action = self.bitten()
        Seat.objects.filter(member=self.kael).delete()
        self.refused_alike(action, words().refusals.damage_set_replay)

    def test_a_fighter_who_can_no_longer_be_seated(self):
        action = self.bitten()
        Character.objects.filter(pk=self.kael.pk).update(fatigue_roll=None)
        self.refused_alike(action, words().refusals.damage_set_replay)

    def test_an_option_no_longer_on_the_menu(self):
        action = self.bitten()
        self.rewritten(action, letter="?")
        self.refused_alike(action, words().refusals.damage_set_replay)

    def test_a_blow_that_asks_for_a_die_its_line_does_not_keep(self):
        """The damage die taken off the line: played again, the blow owes
        a die nobody threw."""
        action = self.bitten()
        self.rewritten(action, **{ROLLS: action.payload[ROLLS][:1]})
        self.refused_alike(action, words().refusals.damage_set_replay)

    def test_a_blow_the_engine_now_refuses(self):
        action = self.bitten()
        with mock.patch.object(
            damage_set, "play", side_effect=ExpeditionRefusal("refused")
        ):
            self.refused_alike(action, words().refusals.damage_set_replay)

    def defend_letter(self) -> str:
        """An option of the wolf's against Kael aimed at nobody, read from
        their pairing: the workbench has moved on from them since the bite
        (issue #520)."""
        return next(
            option.letter
            for option in combat.read_exchange(self.pairing()).options
            if not option.aimed
        )


class TheRunnerTest(DamageSetTestCase):
    """The runner told the loss, on its own: what a later blow and a craft
    standing do, which no blow the test table offers reaches."""

    def runner(self, told: list[dict[str, Any]]) -> damage_set.SetDamageRunner:
        self.bitten()
        pairing = self.pairing()
        attacker = seated(pairing.attacker, ATTACKER_ID)
        target = seated(pairing.target, TARGET_ID)
        laid = combat.lay_pairing(pairing, attacker, target)
        return damage_set.SetDamageRunner(
            laid.state,
            HeldDice([]),
            told.append,
            tarmar_engine_profile(),
            modifier=0,
            set_on=TARGET_ID,
            fatigue=3,
            body=1,
        )

    def blow(self, runner: damage_set.SetDamageRunner) -> None:
        state = runner.state
        runner.apply_damage(
            state.by_id(ATTACKER_ID),
            state.by_id(TARGET_ID),
            7,
            raw=9,
            reaches_body=False,
            chain=[1, 2],
        )

    def test_a_later_blow_on_the_target_writes_and_says_nothing(self):
        told: list[dict[str, Any]] = []
        runner = self.runner(told)
        target = runner.state.by_id(TARGET_ID)
        fatigue, body = target.fatigue, target.body
        self.blow(runner)
        self.blow(runner)
        self.assertEqual((target.fatigue, target.body), (fatigue - 3, body - 1))
        self.assertEqual(
            [
                event[ENGINE_MESSAGE]
                for event in told
                if event[ENGINE_EVENT_TYPE] == BattleEvent.DAMAGE
            ],
            [words().log.damage_set_line.format(name="Kael", fatigue=3, body=1)],
        )
        self.assertEqual(target.fatal_chain, [1, 2])

    def test_a_craft_standing_makes_one_interruption_roll_and_no_more(self):
        told: list[dict[str, Any]] = []
        runner = self.runner(told)
        runner.state.by_id(TARGET_ID).crafting = mock.sentinel.craft
        with mock.patch.object(
            damage_set.SetDamageRunner, "_interruption_roll"
        ) as interruption:
            self.blow(runner)
            self.blow(runner)
        interruption.assert_called_once()

    def test_a_blow_on_anyone_else_is_the_engine_s_own(self):
        told: list[dict[str, Any]] = []
        runner = self.runner(told)
        state = runner.state
        attacker, target = state.by_id(ATTACKER_ID), state.by_id(TARGET_ID)
        with mock.patch.object(TableRunner, "apply_damage") as engine_s:
            runner.apply_damage(
                target, attacker, 7, raw=9, reaches_body=False, chain=[3]
            )
        engine_s.assert_called_once_with(
            target,
            attacker,
            7,
            raw=9,
            reaches_body=False,
            chain=[3],
            body_only=False,
            share_of=None,
            armour_helps=True,
        )
        self.assertFalse(runner.set_done)
        self.assertEqual(told, [])

    def test_no_loss_makes_no_interruption_roll(self):
        told: list[dict[str, Any]] = []
        runner = self.runner(told)
        runner.set_fatigue = runner.set_body = 0
        runner.state.by_id(TARGET_ID).crafting = mock.sentinel.craft
        with mock.patch.object(
            damage_set.SetDamageRunner, "_interruption_roll"
        ) as interruption:
            self.blow(runner)
        interruption.assert_not_called()


class SetDamagePanelTest(HeldDicePanelTestCase):
    def resolved(self) -> str:
        """The wolf's bite on Kael resolved by one press, with named dice;
        the bench drawn."""
        bench = self.chosen()
        face = int(found(r'data-face="(\d+)"', bench).split('"')[1])
        read = workbench.reading(self.expedition, self.game_master)
        assert read.exchange is not None
        workbench.resolve_chosen(
            self.expedition.pk,
            self.game_master,
            read.mark,
            0,
            read.exchange.asked_mark,
            accepted=HeldDie(face, (face,)),
            roller=Named((DAMAGE_FACE,)),
        )
        return self.bench()

    def test_the_control_sets_the_damage_and_the_party_row_shows_it(self):
        bench = self.resolved()
        form = found(r'<details[^>]*id="expedition-workbench-set".*?</details>', bench)
        # Folded away under its one line, named for the blow (issue #553).
        action = self.expedition.events.filter(kind=KIND_ACTION).get()
        self.assertRegex(
            form,
            r'<details class="expedition-control"[^>]*'
            rf'data-expedition-details="workbench-set-{action.sequence}">\s*<summary',
        )
        self.assertIn(
            f">{escape(words().workbench.set_summary.format(target='Kael'))}</summary>",
            form,
        )
        for pool in ("fatigue", "body"):
            self.assertIn(
                f'data-focus-key="workbench-set-{pool}-{action.sequence}"', form
            )
        # The boxes hold what the blow took, 0 of a pool it took nothing
        # from, and nothing is off, Set included.
        self.assertRegex(form, rf'name="fatigue" value="{BITE}"')
        self.assertRegex(form, r'name="body" value="0"')
        self.assertNotIn("disabled", form)
        answer = self.post(
            "workbench_set_damage", {**form_fields(form), "fatigue": "2", "body": "0"}
        )
        self.assertEqual(answer.status_code, 200)
        panels = answer.json()["panels"]
        self.assertIn("party", panels)
        self.assertEqual(Character.objects.get(pk=self.kael.pk).fatigue_damage, 2)
        bench = self.bench(panels["combat"])
        self.assertIn(
            escape(
                words().workbench.outcome_took.format(name="Kael", fatigue=2, body=0)
            ),
            bench,
        )
        self.assertIn(KIND_DAMAGE_SET, self.kinds())

    def set_form(self, bench: str) -> str:
        return found(r'<details[^>]*id="expedition-workbench-set".*?</details>', bench)

    def test_a_loss_past_the_whole_body_is_set_and_shown_true(self):
        """Issue #552: the boxes carry no most, and the party row, the
        combat card and the log show the pool as far below nothing as it
        is."""
        form = self.set_form(self.resolved())
        self.assertNotRegex(form, r"\bmax=")
        self.kael.refresh_from_db()
        fatigue_maximum, body_maximum = self.kael.pools()
        assert fatigue_maximum is not None and body_maximum is not None
        loss = body_maximum * 4
        answer = self.post(
            "workbench_set_damage",
            {**form_fields(form), "fatigue": "0", "body": str(loss)},
        )
        self.assertEqual(answer.status_code, 200)
        panels = answer.json()["panels"]
        self.assertIn(f">{body_maximum - loss}/{body_maximum}<", panels["party"])
        self.assertIn(
            escape(
                words().log.damage_set_line.format(name="Kael", fatigue=0, body=loss)
            ),
            panels["log"],
        )
        self.assertRegex(
            self.set_form(self.bench(panels["combat"])), rf'name="body" value="{loss}"'
        )

    def test_a_loss_the_boxes_cannot_mean_is_refused_in_words(self):
        """What is no whole number from nothing up, and one past what the
        record holds, however long: each a refusal in its own words."""
        fields = form_fields(self.set_form(self.resolved()))
        refusals = words().refusals
        past = refusals.damage_set_past_record.format(target="Kael")
        for body, reason in (
            ("-1", refusals.damage_set_amount),
            ("1.5", refusals.damage_set_amount),
            ("", refusals.damage_set_amount),
            (str(character_services.MAX_POOL_DAMAGE + 1), past),
            (str(2**63), past),
            ("9" * 5000, past),
        ):
            with self.subTest(body=body[:24]):
                answer = self.post("workbench_set_damage", {**fields, "body": body})
                self.assert_refused(answer, reason)
        self.assertNotIn(KIND_DAMAGE_SET, self.kinds())

    def test_the_control_is_disabled_with_its_reason_beside_it(self):
        self.resolved()
        combat.set_stance(
            self.expedition.pk,
            self.game_master,
            combat.member_ref(self.kael.pk),
            PRONE,
            True,
        )
        bench = self.bench()
        form = found(r'<details[^>]*id="expedition-workbench-set".*?</details>', bench)
        self.assertRegex(
            form,
            r'<fieldset[^>]* disabled aria-describedby="expedition-workbench-set-why-not"',
        )
        reason = words().refusals.damage_set_later.format(
            attacker=self.wolf.display_name, target="Kael"
        )
        # Under the fold and not in it, so it is read while the fold is shut.
        self.assertNotIn(escape(reason), form)
        self.assertRegex(
            bench,
            r'</details>\s*<p class="control-why"'
            rf' id="expedition-workbench-set-why-not">{re.escape(escape(reason))}</p>',
        )
        answer = self.post(
            "workbench_set_damage", {**form_fields(form), "fatigue": "2", "body": "0"}
        )
        self.assert_refused(answer, reason)

    def test_the_loss_the_blow_already_takes_is_answered_and_writes_nothing(self):
        form = form_fields(self.set_form(self.resolved()))
        kinds = self.kinds()
        answer = self.post(
            "workbench_set_damage", {**form, "fatigue": str(BITE), "body": "0"}
        )
        self.assertEqual(answer.status_code, 200)
        told = answer.json()
        self.assertIs(told["success"], True)
        self.assertIs(told["unchanged"], True)
        self.assertEqual(
            told["said"],
            words().workbench.set_same.format(target="Kael", fatigue=BITE, body=0),
        )
        # The place beside Set the page writes it in.
        self.assertIn(
            "data-expedition-unchanged",
            self.set_form(self.bench(told["panels"]["combat"])),
        )
        self.assertEqual(self.kinds(), kinds)

    def test_a_post_from_a_page_showing_the_blow_before_is_refused_and_redrawn(self):
        bench = self.resolved()
        form = form_fields(
            found(r'<details[^>]*id="expedition-workbench-set".*?</details>', bench)
        )
        self.post("workbench_set_damage", {**form, "fatigue": "1", "body": "0"})
        answer = self.post(
            "workbench_set_damage", {**form, "fatigue": "2", "body": "0"}
        )
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json()["error"], words().refusals.damage_set_moved_on)


class RecordTest(DamageSetTestCase):
    def test_the_line_is_undoable_and_seals_with_the_character(self):
        action = self.bitten()
        line = self.set(action, 1, 0)
        self.assertTrue(line.undoable)
        self.assertEqual(undo._touched(line), {self.kael.pk})
        self.assertEqual(line.payload[damage_set.PAYLOAD_ACTION], action.sequence)
        self.assertEqual(action.kind, KIND_ACTION)


class AimedTest(TestCase):
    """Whether a line was aimed: as the resolving wrote it, or, on a line
    written before it said, by the line's shape."""

    def aimed(self, **payload: Any) -> bool:
        return damage_set.aimed(ExpeditionEvent(payload=payload))

    def test_the_line_says(self):
        self.assertTrue(self.aimed(**{PAYLOAD_AIMED: True}))
        self.assertFalse(
            self.aimed(
                **{PAYLOAD_AIMED: False, PAYLOAD_SEATS: [{}, {}], PAYLOAD_PAIRING: 1}
            )
        )

    def test_an_older_line_with_two_parts_and_a_pairing_was_aimed(self):
        self.assertTrue(self.aimed(**{PAYLOAD_SEATS: [{}, {}], PAYLOAD_PAIRING: 1}))

    def test_an_older_line_with_one_part_and_no_pairing_was_not(self):
        self.assertFalse(self.aimed(**{PAYLOAD_SEATS: [{}], PAYLOAD_PAIRING: None}))


class OlderLineTest(DamageSetTestCase):
    def test_a_blow_written_before_the_line_said_it_was_aimed_may_be_set(self):
        action = self.bitten()
        payload = {
            key: value for key, value in action.payload.items() if key != PAYLOAD_AIMED
        }
        ExpeditionEvent.objects.filter(pk=action.pk).update(payload=payload)
        action.refresh_from_db()
        self.assertEqual(self.setting(action).why_not, "")


class MatchedDiceTest(TestCase):
    """The blow's own dice answer the action played again only while it
    asks for the same rolls; from the first that differs, dice are thrown
    new and the blow's own left over."""

    ATTACK = KeptRoll("1d20", "attack", HeldDie(12, (12,)))
    DAMAGE = KeptRoll("1d6+1", "damage", HeldDie(3, None))
    STAND_IN = KeptRoll(STAND_IN_ROLL, STAND_IN_PURPOSE, HeldDie(4, (4,)))
    LATER = KeptRoll("1d20", "attack", HeldDie(17, (17,)))

    def asked(self, dice: MatchedDice, *rolls: KeptRoll) -> list[RollRecord]:
        return [dice.roll(roll.specification, purpose=roll.purpose) for roll in rolls]

    def test_the_same_rolls_take_the_blow_s_own_dice_stated_or_thrown(self):
        dice = MatchedDice([self.ATTACK, self.DAMAGE], Named())
        attack, damage = self.asked(dice, self.ATTACK, self.DAMAGE)
        self.assertEqual((attack.faces, attack.total), ((12,), 12))
        self.assertEqual(damage.total, 3 + 1)
        self.assertEqual(dice.new_rolls, [False, False])
        self.assertEqual(dice.stated_rolls, [False, True])
        self.assertEqual(dice.left_over, [])

    def test_a_roll_skipped_throws_every_die_after_it_new(self):
        """The blow made a stand-in roll and a later one; played again, it
        skips the stand-in, so the later roll is not answered with it."""
        dice = MatchedDice(
            [self.ATTACK, self.DAMAGE, self.STAND_IN, self.LATER], Named((9,))
        )
        later = self.asked(dice, self.ATTACK, self.DAMAGE, self.LATER)[-1]
        self.assertEqual(later.faces, (9,))
        self.assertEqual(dice.new_rolls, [False, False, True])
        self.assertEqual(dice.left_over, [self.STAND_IN, self.LATER])

    def test_a_roll_added_is_thrown_new_and_so_is_every_die_after_it(self):
        dice = MatchedDice([self.ATTACK, self.DAMAGE, self.LATER], Named((2,), (5,)))
        stand_in, later = self.asked(
            dice, self.ATTACK, self.DAMAGE, self.STAND_IN, self.LATER
        )[2:]
        self.assertEqual((stand_in.faces, later.faces), ((2,), (5,)))
        self.assertEqual(dice.new_rolls, [False, False, True, True])
        self.assertEqual(dice.stated_rolls, [False, True, False, False])
        self.assertEqual(dice.left_over, [self.LATER])

    def test_the_same_dice_for_another_purpose_is_another_roll(self):
        dice = MatchedDice([self.ATTACK], Named((6,)))
        record = dice.roll("1d20", purpose="defence")
        self.assertEqual(record.faces, (6,))
        self.assertEqual(dice.new_rolls, [True])
        self.assertEqual(dice.left_over, [self.ATTACK])


class DiceTheSettingAsksForTest(DamageSetTestCase):
    """No option on the test table makes a roll after a craft's
    interruption roll, so no later die is seen thrown new here; the dice's
    own tests (:class:`MatchedDiceTest`) hold that."""

    def test_an_interruption_roll_the_setting_adds_is_thrown_new(self):
        """The blow missed; set to hurt Kael with a craft standing, the
        setting makes an interruption roll the blow never did."""
        action = self.bitten(miss=True)
        kept = action.payload[ROLLS]
        with a_craft_standing(setting_only=True):
            line = self.set(action, 2, 0, roller=Named((STAND_IN_FACE,)))
        rolls = line.payload[ROLLS]
        self.assertEqual(len(rolls), len(kept) + 1)
        self.assertEqual(
            [roll[damage_set.ROLL_NEW] for roll in rolls],
            [False] * len(kept) + [True],
        )
        self.assertEqual(
            (rolls[-1]["purpose"], rolls[-1]["faces"]),
            (STAND_IN_PURPOSE, [STAND_IN_FACE]),
        )
        self.assertEqual(line.payload[damage_set.PAYLOAD_LEFT_OVER], [])
        self.assertEqual(self.kael_pools()[0], self.kael_seated().max_fatigue - 2)

    def test_an_interruption_roll_the_setting_skips_is_set_aside_and_said(self):
        """The bite landed on Kael with a craft standing and made its
        interruption roll; set to do nothing, the action asks for none, and
        the die is set aside and said to be, under the setting's line and
        in the workbench's outcome."""
        with a_craft_standing():
            self.chosen()
            action = self.resolve_now(
                Named((self.hit(),), (DAMAGE_FACE,), (STAND_IN_FACE,))
            )
            kept = action.payload[ROLLS]
            self.assertEqual(kept[-1]["purpose"], STAND_IN_PURPOSE)
            self.assertEqual(self.setting(action).why_not, "")
            line = self.set(action, 0, 0)
        self.assertEqual(
            [roll["purpose"] for roll in line.payload[ROLLS]],
            [roll["purpose"] for roll in kept[:-1]],
        )
        self.assertFalse(any(roll[damage_set.ROLL_NEW] for roll in line.payload[ROLLS]))
        self.assertEqual(line.payload[damage_set.PAYLOAD_LEFT_OVER], [kept[-1]])
        said = words().log.damage_set_left_over.format(totals=STAND_IN_FACE)
        self.assertEqual(line.lines[-1], said)
        self.expedition.refresh_from_db()
        outcome = workbench.reading(self.expedition, self.game_master).last_blow
        assert outcome is not None
        self.assertIn(Detail(said), outcome.entry.details)


class TouchesTest(DamageSetTestCase):
    """Which later lines stand in the way of a setting, read from what each
    kind keeps; a kind not known stands in the way."""

    def setUp(self):
        super().setUp()
        self.bitten()
        pairing = self.pairing()
        self.seats = [pairing.attacker, pairing.target]
        self.kael_seat = pairing.target
        self.elsewhere = max(seat.pk for seat in Seat.objects.all()) + 1

    def touches(self, kind: str, payload: dict[str, Any]) -> bool:
        return damage_set._touches(
            ExpeditionEvent(expedition=self.expedition, kind=kind, payload=payload),
            self.seats,
        )

    def test_a_turn_by_the_seats_whose_table_states_it_kept(self):
        self.assertTrue(
            self.touches(KIND_TURN, {TURN_TABLE_STATES: {str(self.kael_seat.pk): {}}})
        )
        self.assertFalse(
            self.touches(KIND_TURN, {TURN_TABLE_STATES: {str(self.elsewhere): {}}})
        )

    def test_a_weapon_readied_by_its_seat(self):
        self.assertTrue(self.touches(KIND_READIED, {SEAT_ID: self.kael_seat.pk}))
        self.assertFalse(self.touches(KIND_READIED, {SEAT_ID: self.elsewhere}))

    def test_a_fight_closed_by_the_characters_it_closed(self):
        self.assertTrue(
            self.touches(KIND_FIGHT_CLOSED, {PAYLOAD_CLOSED: [self.kael.pk]})
        )
        self.assertFalse(
            self.touches(KIND_FIGHT_CLOSED, {PAYLOAD_CLOSED: [self.mira.pk]})
        )

    def test_an_encounter_cleared_by_the_figures_it_brought(self):
        encounter = self.wolf.encounter_id
        self.assertTrue(
            self.touches(KIND_ENCOUNTER_CLEARED, {PAYLOAD_ENCOUNTER: encounter})
        )
        self.assertFalse(
            self.touches(KIND_ENCOUNTER_CLEARED, {PAYLOAD_ENCOUNTER: encounter + 1})
        )

    def test_dice_let_go_by_the_names_of_the_two(self):
        for kind in (KIND_DICE_SET_ASIDE, KIND_DICE_LET_GO):
            with self.subTest(kind=kind):
                self.assertTrue(
                    self.touches(
                        kind,
                        {
                            LET_GO_ATTACKER: self.wolf.display_name,
                            LET_GO_TARGET: "Mira",
                        },
                    )
                )
                self.assertFalse(
                    self.touches(kind, {LET_GO_ATTACKER: "Mira", LET_GO_TARGET: "Mira"})
                )

    def test_an_action_or_a_setting_by_the_seats_it_names(self):
        for kind in (KIND_ACTION, KIND_DAMAGE_SET):
            with self.subTest(kind=kind):
                self.assertTrue(
                    self.touches(
                        kind,
                        {
                            PAYLOAD_SEATS: [
                                {SEAT: self.elsewhere},
                                {SEAT: self.kael_seat.pk},
                            ]
                        },
                    )
                )
                self.assertFalse(
                    self.touches(kind, {PAYLOAD_SEATS: [{SEAT: self.elsewhere}]})
                )

    def test_a_kind_not_known_stands_in_the_way(self):
        self.assertTrue(self.touches("a_kind_not_known", {}))
