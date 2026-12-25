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

from typing import Any
from unittest import mock

from django.utils.html import escape

from battle.profiles import tarmar_engine_profile
from characters.models import Character
from expeditions import combat, damage_set, encounters, falls, undo, workbench
from expeditions.combat import ATTACKER_ID, TARGET_ID
from expeditions.dice import HeldDice
from expeditions.models import (
    KIND_ACTION,
    KIND_DAMAGE_SET,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.resolve import FATIGUE_LOST, PAYLOAD_ENGINE, PAYLOAD_SEATS, ROLLS
from expeditions.seating import PRONE, save_due, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.table import ENGINE_PAYLOAD, TableRunner
from expeditions.wording import words

from .test_encounter_views import found
from .test_held_dice import HeldDicePanelTestCase
from .test_refine import form_fields
from .test_resolve import Named
from .test_workbench_resolve import DAMAGE_FACE, ResolveTestCase

#: What the wolf's bite does with each damage die a 3: 1d6+1.
BITE = DAMAGE_FACE + 1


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

    def set(self, action: ExpeditionEvent, fatigue: Any, body: Any, **kwargs: Any):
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
        kael = self.kael_seated()
        self.assertEqual(
            (shown.most_fatigue, shown.most_body), (kael.max_fatigue, kael.max_body)
        )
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
        outcome = self.read().outcome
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
            outcome.lines,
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
                    event["message"]
                    for event in line.payload[PAYLOAD_ENGINE]
                    if event["event_type"] == damage_set.DAMAGE_EVENT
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
                    event["message"]
                    for event in action.payload[PAYLOAD_ENGINE]
                    if event["event_type"] == damage_set.DAMAGE_EVENT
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
    def test_any_whole_number_up_to_the_pool_and_nothing_else(self):
        action = self.bitten()
        shown = self.setting(action)
        refused_as = words().refusals.damage_set_amount.format(
            target="Kael", fatigue=shown.most_fatigue, body=shown.most_body
        )
        for fatigue, body in (
            (-1, 0),
            (0, -1),
            (shown.most_fatigue + 1, 0),
            (0, shown.most_body + 1),
            (True, 0),
            ("3", 0),
            (None, 0),
        ):
            with self.subTest(fatigue=fatigue, body=body):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.set(action, fatigue, body)
                self.assertEqual(str(refused.exception), refused_as)
        # The whole pool is not refused: a lethal amount is the Game
        # Master's to set.
        self.set(action, shown.most_fatigue, shown.most_body)

    def test_the_loss_it_takes_now_is_refused_as_no_change(self):
        action = self.bitten()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.set(action, BITE, 0)
        self.assertEqual(
            str(refused.exception),
            words().refusals.damage_set_same.format(
                target="Kael", fatigue=BITE, body=0
            ),
        )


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
            if event["event_type"] == damage_set.DAMAGE_EVENT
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

    def defend_letter(self) -> str:
        read = self.read()
        assert read.exchange is not None
        return next(
            option.letter for option in read.exchange.options if not option.aimed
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
            [event["message"] for event in told if event["event_type"] == "damage"],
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
            roller=Named((face,), (DAMAGE_FACE,)),
        )
        return self.bench()

    def test_the_control_sets_the_damage_and_the_party_row_shows_it(self):
        bench = self.resolved()
        form = found(r'<form[^>]*id="expedition-workbench-set".*?</form>', bench)
        self.assertNotRegex(form, r"<fieldset[^>]* disabled")
        self.assertRegex(form, rf'name="fatigue" value="{BITE}"')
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
        form = found(r'<form[^>]*id="expedition-workbench-set".*?</form>', bench)
        self.assertRegex(
            form,
            r'<fieldset[^>]* disabled aria-describedby="expedition-workbench-set-why-not"',
        )
        reason = words().refusals.damage_set_later.format(
            attacker=self.wolf.display_name, target="Kael"
        )
        self.assertIn(escape(reason), form)
        answer = self.post(
            "workbench_set_damage", {**form_fields(form), "fatigue": "2", "body": "0"}
        )
        self.assert_refused(answer, reason)

    def test_a_post_from_a_page_showing_the_blow_before_is_refused_and_redrawn(self):
        bench = self.resolved()
        form = form_fields(
            found(r'<form[^>]*id="expedition-workbench-set".*?</form>', bench)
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
