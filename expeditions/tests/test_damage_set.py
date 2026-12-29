"""The damage of a blow set by hand (tarmar-studio #427, #594).

The Game Master's override of what a blow does to its target, set in the
Action Resolution panel before the blow is accepted. These tests hold the
record to the set loss and the engine's own reading of it (down or up, a save
owed), the runner told the loss to one write of the pools, one unconsciousness
check and at most one interruption roll, and the most it may be to what the
record holds. What the panel makes of the points is test_action_accept.py's.

A line of the log that set a blow's damage once it was written, as the release
before did, is still read beside its blow and still undone.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from unittest import TestCase, mock

from django.db.backends.base.operations import BaseDatabaseOperations
from tarmar_engine.state import CombatantState

from battle.models import BattleEvent
from battle.profiles import tarmar_engine_profile
from characters import services as character_services
from characters.models import MAX_INT_FIELD_VALUE, Character
from expeditions import action_due, combat, damage_set, encounters, undo, workbench
from expeditions.combat import ATTACKER_ID, TARGET_ID
from expeditions.dice import HeldDice
from expeditions.log_entries import plain_entry_of
from expeditions.models import (
    ARC_FRONT,
    KIND_DAMAGE_SET,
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
)
from expeditions.seating import PRONE, save_due, seated
from expeditions.services import POOL_DAMAGE_FIELDS, ExpeditionRefusal
from expeditions.table import (
    ENGINE_EVENT_TYPE,
    ENGINE_MESSAGE,
    ENGINE_PAYLOAD,
    MELEE_DISTANCE,
    TableRunner,
    lay_out,
)
from expeditions.wording import words

from .helpers import action_shown, pair, stopped_by_the_dead
from .older_release import set_damage_the_old_way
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
#: And for the craft, which nothing reads but whether there is one: words, so
#: that a table holding it can be fingerprinted (combat.table_mark).
STAND_IN_CRAFT = "a craft"
#: The kinds of target, by the record that keeps their wounds.
KINDS_OF_TARGET = ("monster", "person", "member")


@contextmanager
def a_craft_standing() -> Iterator[None]:
    """Kael with a craft standing on every table an action is played on; its
    interruption roll, when damage lands on
    him, a stand-in die thrown on the runner's dice and nothing more."""
    laid = TableRunner.__init__

    def init(runner: TableRunner, state: Any, *args: Any, **kwargs: Any) -> None:
        laid(runner, state, *args, **kwargs)
        state.by_id(TARGET_ID).crafting = STAND_IN_CRAFT

    def interruption(runner: TableRunner, combatant: Any, chain: Any) -> None:
        runner.roller.roll(STAND_IN_ROLL, purpose=STAND_IN_PURPOSE)

    with (
        mock.patch.object(TableRunner, "__init__", init),
        mock.patch.object(TableRunner, "_interruption_roll", interruption),
    ):
        yield


class DamageSetTestCase(ResolveTestCase):
    """The wolf's bite on Kael, chosen on the workbench."""

    def throw(self, *faces: int) -> action_due.ActionReading:
        """Throw for the action chosen, the dice named."""
        thrown = action_due.throw(
            self.expedition.pk,
            self.game_master,
            roller=Named(*((face,) for face in faces)),
        )
        assert thrown is not None
        return thrown

    def shown(self) -> action_due.Shown:
        """The action as a page just drawn shows it."""
        read = self.read()
        thrown = action_due.reading(self.expedition, read)
        assert thrown is not None
        return action_shown(read, thrown)

    def set_points(self, points: tuple[object, object]) -> None:
        """Type the points lost in the panel."""
        action_due.change(
            self.expedition.pk, self.game_master, self.shown(), {}, points
        )

    def accept(self, points: tuple[object, object] | None = None) -> ExpeditionEvent:
        """Accept the action as it shows, the points typed first."""
        if points is not None:
            self.set_points(points)
        return action_due.accept(self.expedition.pk, self.game_master, self.shown(), {})

    def bitten(
        self, points: tuple[int, int] | None = None, *, miss: bool = False
    ) -> ExpeditionEvent:
        """The wolf's bite on Kael taken: a hit, or a miss by one; with the
        points he loses set, or as the dice give."""
        self.chosen()
        hit = self.hit()
        self.throw(*((hit - 1,) if miss else (hit, DAMAGE_FACE)))
        return self.accept(points)

    def set_after(
        self, action: ExpeditionEvent, fatigue: int, body: int
    ) -> ExpeditionEvent:
        """A line of the release before's, setting a blow's damage."""
        return set_damage_the_old_way(
            self.expedition.pk, self.game_master, action, (fatigue, body)
        )

    def kael_pools(self) -> tuple[int, int]:
        kael = Character.objects.get(pk=self.kael.pk)
        assert kael.current_fatigue is not None and kael.current_body is not None
        return kael.current_fatigue, kael.current_body

    def kael_max_fatigue(self) -> int:
        return seated(Seat(expedition=self.expedition, member=self.kael), 1).max_fatigue

    def kael_seated(self) -> CombatantState:
        return seated(Seat.objects.get(member=self.kael), TARGET_ID)

    def hurt_kael(self, fatigue: int, body: int) -> None:
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=fatigue, body_damage=body
        )


class SetTheLossTest(DamageSetTestCase):
    def test_a_monster_s_loss_set_up_and_its_outcome_shown(self):
        letter = self.the_attack(self.kael_at_the_wolf()).letter
        chosen = {"actor": self.kael_ref, "target": self.wolf_ref, "letter": letter}
        self.choose(**chosen)
        self.choose(**chosen, response=workbench.RESPONSE_NONE)
        rules = self.throw(self.hit(), DAMAGE_FACE).loss
        event = self.accept((rules[0] + 2, 1))
        wolf = ExpeditionFigure.objects.get(pk=self.wolf.pk)
        self.assertEqual((wolf.fatigue_damage, wolf.body_damage), (rules[0] + 2, 1))
        outcome = self.read().last_blow
        assert outcome is not None
        self.assertEqual(
            outcome.losses,
            (
                words().workbench.outcome_took.format(
                    name=self.wolf.display_name, fatigue=rules[0] + 2, body=1
                ),
            ),
        )
        self.assertEqual(outcome.entry, plain_entry_of(event, ()))

    def test_a_drop_the_dice_made_is_taken_away(self):
        """Kael left two Fatigue: the bite the dice give drops him; set to
        one, he stays up and owes no save."""
        self.hurt_kael(self.kael_max_fatigue() - BITE + 2, 0)
        self.bitten()
        self.assertFalse(self.kael_seated().conscious)
        self.undo_last()
        self.bitten((1, 0))
        kael = self.kael_seated()
        self.assertTrue(kael.conscious)
        self.assertFalse(kael.prone)
        self.assertFalse(save_due(kael))
        self.assertNotIn(PRONE, Seat.objects.get(member=self.kael).table_state)

    def test_a_drop_the_dice_did_not_make_is_made_and_owes_its_save(self):
        """Ten Fatigue before the blow; forty-five takes it past half its
        pool below nothing, where the engine asks a save."""
        self.hurt_kael(self.kael_max_fatigue() - 10, 0)
        event = self.bitten((45, 0))
        kael = self.kael_seated()
        self.assertFalse(kael.conscious)
        self.assertTrue(save_due(kael))
        # The engine's own fall, among the lines.
        statuses = [
            one
            for one in event.payload[PAYLOAD_ENGINE]
            if (one[ENGINE_PAYLOAD] or {}).get("unconscious")
        ]
        self.assertEqual(len(statuses), 1)
        # And it goes again with the undo.
        self.undo_last()
        self.assertEqual(self.kael_pools(), (10, self.kael.pools()[1]))
        self.assertIn(self.read().actor, ("", self.wolf_ref))

    def test_a_miss_set_to_hurt_writes_the_loss_after_the_action(self):
        """No blow reached Kael: the loss is written once, after the action,
        and the fight it opens goes with its undo."""
        before = self.kael_pools()
        event = self.bitten((3, 0), miss=True)
        self.assertEqual(self.kael_pools(), (before[0] - 3, before[1]))
        self.assertIn(
            words().log.damage_set_line.format(name="Kael", fatigue=3, body=0),
            event.lines,
        )
        self.assertIsNotNone(Seat.objects.get(member=self.kael).started_pools)
        self.undo_last()
        self.assertEqual(self.kael_pools(), before)

    def test_a_blow_set_to_nothing_opens_no_fight(self):
        before = self.kael_pools()
        self.bitten((0, 0))
        self.assertEqual(self.kael_pools(), before)
        self.assertIsNone(Seat.objects.get(member=self.kael).started_pools)


class TheOutcomeStaysTest(DamageSetTestCase):
    """A blow that fells its target, or whose actor falls after it, keeps its
    outcome above the choices, while the workbench moves on to the next actor
    (issue #520)."""

    def test_a_felling_blow_keeps_its_outcome(self):
        self.hurt_kael(self.kael_max_fatigue() - BITE + 2, 0)
        event = self.bitten()
        read = self.read()
        assert read.last_blow is not None
        self.assertEqual(read.last_blow.entry, plain_entry_of(event, ()))
        # The workbench has moved on past Kael, who cannot act: down, his
        # entry in Select actor says so.
        self.assertNotIn(read.actor, ("", self.wolf_ref, self.kael_ref))
        self.assertEqual(read.target, "")
        self.assertEqual(
            next(one for one in read.actors if one.ref == self.kael_ref).why_not,
            words().combat_panel.is_down.format(name="Kael"),
        )

    def test_an_actor_felled_since_keeps_the_outcome(self):
        """The wolf felled by hand after its bite, and that taken back, which
        leaves the workbench where it moved on to."""
        event = self.bitten()
        moved_to = self.read().actor
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=0
        )
        for undoes in (False, True):
            with self.subTest(undone=undoes):
                if undoes:
                    self.undo_last()
                read = self.read()
                assert read.last_blow is not None
                self.assertEqual(read.last_blow.entry, plain_entry_of(event, ()))
        self.assertEqual(self.read().actor, moved_to)


@dataclass(frozen=True)
class Struck:
    """A blow shown on one kind of target.

    Attributes:
        ref: How the page names the target.
        record: The row that keeps the target's wounds.
        before: The target seated as it stood before the blow.
        most: The most damage the record's columns hold.
    """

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
        """A blow on one kind of target shown and not accepted, the target
        carrying a wound already, so a loss is seen to add to it."""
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
        self.throw(self.hit(), DAMAGE_FACE)
        return Struck(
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
        laid = lay_out(attacker, struck.before, arc=ARC_FRONT, distance=MELEE_DISTANCE)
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

    def test_a_blow_set_to_nothing_or_undone_leaves_the_last_save(self):
        """A blow that hurts asks for another save; one set to nothing leaves
        the save made at the pools it found, and an undo gives it back
        (expeditions.falls.saves_owed)."""
        none = character_services.LastSave("", None)
        for kind in KINDS_OF_TARGET:
            with self.subTest(kind=kind):
                struck = self.struck(kind)
                found_at = self.last_save(struck)
                self.assertTrue(found_at.pools)
                for points, after in (((0, 0), found_at), ((1, 0), none)):
                    self.accept(points)
                    self.assertEqual(self.last_save(struck), after)
                    self.undo_last()
                    self.assertEqual(self.last_save(struck), found_at)
                    struck = self.struck(kind)
                    found_at = self.last_save(struck)

    def test_a_loss_past_both_pools_is_what_a_blow_of_that_size_gives(self):
        for kind in KINDS_OF_TARGET:
            with self.subTest(kind=kind):
                struck = self.struck(kind)
                whole = max(struck.before.max_fatigue, struck.before.max_body)
                loss = whole * 3
                line = self.accept((loss, loss))
                # Added to the wounds it carried, none of it cut.
                self.assertEqual(self.damage(struck), (loss + 2, loss + 1))
                part = line.payload[PAYLOAD_SEATS][1]
                self.assertEqual((part[FATIGUE_LOST], part[BODY_LOST]), (loss, loss))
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
                self.assertIn(
                    words().log.damage_set_line.format(
                        name=struck.before.name, fatigue=loss, body=loss
                    ),
                    line.lines,
                )
                self.undo_last()
                self.assertEqual(self.damage(struck), (2, 1))

    def test_the_most_the_record_holds_is_set_and_one_more_is_refused(self):
        """The wounds carried before the blow count: the loss and they
        together must fit the column."""
        for kind in KINDS_OF_TARGET:
            with self.subTest(kind=kind):
                struck = self.struck(kind)
                kinds = self.kinds()
                fatigue, body = struck.most - 2, struck.most - 1
                for past in ((fatigue + 1, 0), (0, body + 1), (10**18, 10**18)):
                    with self.assertRaises(ExpeditionRefusal) as refused:
                        self.set_points(past)
                    self.assertEqual(
                        str(refused.exception),
                        words().refusals.damage_set_past_record.format(
                            target=struck.before.name
                        ),
                    )
                self.assertEqual((self.damage(struck), self.kinds()), ((2, 1), kinds))
                self.accept((fatigue, body))
                self.assertEqual(self.damage(struck), (struck.most, struck.most))
                self.undo_last()
                self.assertEqual(self.damage(struck), (2, 1))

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


class TheRunnerTest(DamageSetTestCase):
    """The runner told the loss, on its own: what a later blow and a craft
    standing do, which no blow the test table offers reaches."""

    def runner(self, told: list[dict[str, Any]]) -> damage_set.SetDamageRunner:
        pairing = Pairing.objects.first() or pair(
            self.expedition.pk, self.wolf_ref, self.kael_ref
        )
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

    def test_each_shape_of_loss_is_one_write_one_check_and_its_own_line(self):
        for fatigue, body in ((3, 0), (0, 3), (2, 2), (5, 1), (0, 0)):
            with self.subTest(fatigue=fatigue, body=body):
                told: list[dict[str, Any]] = []
                runner = self.runner(told)
                runner.set_fatigue, runner.set_body = fatigue, body
                target = runner.state.by_id(TARGET_ID)
                before = target.fatigue, target.body
                with mock.patch.object(
                    runner, "check_unconsciousness", wraps=runner.check_unconsciousness
                ) as check:
                    self.blow(runner)
                    self.blow(runner)
                check.assert_called_once()
                self.assertEqual(
                    (target.fatigue, target.body),
                    (before[0] - fatigue, before[1] - body),
                )
                # Its own sentence, and no armour's word from the rules.
                self.assertEqual(
                    [event[ENGINE_MESSAGE] for event in told],
                    [
                        words().log.damage_set_line.format(
                            name="Kael", fatigue=fatigue, body=body
                        )
                    ],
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


class AnOlderSettingTest(DamageSetTestCase):
    """A blow's damage set once it was on the record, by the release before."""

    def took(self, fatigue: int, body: int) -> tuple[str, ...]:
        return (
            words().workbench.outcome_took.format(
                name="Kael", fatigue=fatigue, body=body
            ),
        )

    def assert_stands_on(self, line: ExpeditionEvent, fatigue: int, body: int) -> None:
        """The last blow is drawn as the newest setting left it."""
        outcome = self.read().last_blow
        assert outcome is not None
        self.assertEqual(outcome.entry, plain_entry_of(line, ()))
        self.assertEqual(outcome.losses, self.took(fatigue, body))

    def test_the_blow_reads_as_its_newest_setting_and_each_undo_steps_back(self):
        before = self.kael_pools()
        action = self.bitten()
        first = self.set_after(action, 1, 0)
        self.assertEqual(self.kael_pools(), (before[0] - 1, before[1]))
        self.assert_stands_on(first, 1, 0)
        second = self.set_after(action, 6, 2)
        self.assertEqual(self.kael_pools(), (before[0] - 6, before[1] - 2))
        self.assert_stands_on(second, 6, 2)
        self.assertEqual(self.shown_undo(), second.sequence)
        self.undo_last()
        self.assertEqual(self.kael_pools(), (before[0] - 1, before[1]))
        self.assert_stands_on(first, 1, 0)
        self.undo_last()
        self.assertEqual(self.kael_pools(), (before[0] - BITE, before[1]))
        self.assert_stands_on(action, BITE, 0)
        self.undo_last()
        self.assertEqual(self.kael_pools(), before)

    def test_a_drop_it_made_goes_with_its_undo(self):
        self.hurt_kael(self.kael_max_fatigue() - 10, 0)
        self.set_after(self.bitten(), 45, 0)
        self.assertTrue(save_due(self.kael_seated()))
        self.undo_last()
        kael = self.kael_seated()
        self.assertTrue(kael.conscious)
        self.assertFalse(save_due(kael))

    def test_the_fight_it_closed_is_open_again_once_undone(self):
        action = self.bitten()
        opened = Seat.objects.get(member=self.kael).started_pools
        self.assertIsNotNone(opened)
        self.set_after(action, 0, 0)
        self.assertIsNone(Seat.objects.get(member=self.kael).started_pools)
        self.undo_last()
        self.assertEqual(Seat.objects.get(member=self.kael).started_pools, opened)

    def test_undo_stops_at_it_while_the_one_it_was_set_for_is_dead(self):
        line = self.set_after(self.bitten(), 1, 0)
        self.assertEqual(line.kind, KIND_DAMAGE_SET)
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        self.assertEqual(
            undo.next_undo(self.expedition),
            (line, stopped_by_the_dead("Kael")),
        )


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
