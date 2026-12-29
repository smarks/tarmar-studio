"""Who falls, who owes a survival save and who dies on the combat table
(tarmar-studio #427).

A monster's save is held to the engine's own, run beside it on the same
dice. A character's is the record's own, with the dice named.
"""

from unittest import mock

from django.core.exceptions import PermissionDenied
from django.utils.html import escape
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState, CombatantState

from battle.models import BattleEvent
from battle.profiles import tarmar_engine_profile
from characters import services as character_services
from characters.constants import MAX_DEATH_CAUSE_LENGTH
from characters.models import Character
from characters.services import CharacterChangeError
from common.rolling import Roller
from common.test_helpers import too_long_refusal
from expeditions import due, encounters, falls, services, undo, workbench
from expeditions.combat import ATTACKER_ID, combat_table, read_exchange
from expeditions.dice import HeldDice, HeldDie
from expeditions.encounters import PAYLOAD_FIGURE, PAYLOAD_ROLLS, encounter_groups
from expeditions.log_entries import heading_of
from expeditions.models import (
    KIND_DEATH,
    KIND_REVIVE,
    KIND_SURVIVAL_SAVE,
    KIND_TURN,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.panels import TURN_PANELS
from expeditions.resolve import engine_lines
from expeditions.seating import fall_of, figure_ref, member_ref, save_due, seated
from expeditions.services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    PAYLOAD_SAVED,
    ExpeditionRefusal,
    MovedOn,
)
from expeditions.table import ENGINE_EVENT_TYPE
from expeditions.undo import PAYLOAD_UNDONE, SetAside, next_undo
from expeditions.wording import words

from .helpers import (
    begin_next_turn,
    keeping_nothing,
    pair,
    press_undo,
    roll_fighter_save,
    survival_save_showing,
)
from .test_resolve import A_HIT, DAMAGE, Named, ResolveTestCase

#: Three dice of a survival save: all ones is made by anybody, all sixes is
#: failed by anybody.
MADE = [(1,)]
FAILED = [(6,)]


class FallTestCase(ResolveTestCase):
    """The wolf set against Kael, and ways to bring a fighter down."""

    def wolf_now(self) -> ExpeditionFigure:
        return ExpeditionFigure.objects.get(pk=self.wolf.pk)

    def bring_the_wolf_to(self, *, body: int) -> None:
        """Leave the wolf with ``body`` Body, by its own damage."""
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            body_damage=self.wolf.body_maximum - body
        )

    def the_wolf_dying(self) -> None:
        """Deep enough below nothing to owe a save by any reckoning."""
        self.bring_the_wolf_to(body=-self.wolf.body_maximum)

    def kael_dying(self) -> None:
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2
        )

    def seated_wolf(self):
        return seated(Seat(figure=self.wolf_now()), ATTACKER_ID)

    def wolf_card(self):
        self.expedition.refresh_from_db()
        (group,) = [
            group
            for group in encounter_groups(self.expedition)
            if any(card.figure.pk == self.wolf.pk for card in group.cards)
        ]
        return next(card for card in group.cards if card.figure.pk == self.wolf.pk)

    def fighter_card(self, ref: str):
        self.expedition.refresh_from_db()
        table = combat_table(self.expedition)
        return next(card for card in (*table.party, *table.others) if card.ref == ref)

    def save(self, fighter: str, dice=None, actor=None):
        self.dice = Named(*(dice or []))
        return roll_fighter_save(
            self.expedition.pk,
            actor or self.game_master,
            fighter,
            roller=self.dice if dice else None,
        )

    def undo(self):
        return press_undo(self.expedition.pk, self.game_master)


class AMonsterFallsTest(FallTestCase):
    def test_at_nothing_it_is_down_as_the_engine_says_and_its_cards_say_so(self):
        said = words().combat_panel
        standing = self.wolf_card().fall
        assert standing is not None
        self.assertEqual(standing, fall_of(self.seated_wolf()))
        self.assertEqual((standing.state, standing.is_dead), ("", False))
        self.assertFalse(save_due(self.seated_wolf()))
        self.bring_the_wolf_to(body=0)
        figure = self.seated_wolf()
        self.assertTrue(figure.alive)
        self.assertFalse(figure.conscious)
        self.assertTrue(figure.prone)
        fall = self.wolf_card().fall
        assert fall is not None
        self.assertEqual((fall.state, fall.is_dead), (said.unconscious, False))
        self.assertEqual(self.wolf_card().ref, self.wolf_ref)
        self.assertEqual(self.fighter_card(self.wolf_ref).state, said.unconscious)
        # Priced nothing, as the engine prices one out of the fight, from
        # either side of a pairing.
        mine = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        self.assertEqual(read_exchange(mine).line, "")
        self.assertEqual(read_exchange(self.fresh(self.wolf_at_kael)).line, "")

    def test_a_dead_monster_is_seated_as_the_engine_leaves_one_it_kills(self):
        self.the_wolf_dying()
        killed, _lines = AMonsterSSaveTest.engine_alone(self, 6, 6, 6)  # type: ignore[arg-type]
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(is_dead=True)
        figure = self.seated_wolf()
        self.assertEqual(
            (figure.alive, figure.conscious, figure.prone),
            (killed.alive, killed.conscious, True),
        )
        self.assertEqual((figure.alive, figure.conscious), (False, False))
        self.assertFalse(save_due(figure))

    def test_only_the_unconscious_owe_a_save_as_the_engine_s_phase_has_it(self):
        """The engine's sixth phase passes over a figure that is conscious,
        however deep its pools: so does the dashboard's reading."""
        self.the_wolf_dying()
        figure = self.seated_wolf()
        self.assertTrue(save_due(figure))
        figure.conscious = True
        self.assertFalse(save_due(figure))
        dice = Named(*FAILED)
        TurnRunner(
            BattleState(arena_radius=1, combatants=[figure]),
            dice,
            lambda event: None,
            tarmar_engine_profile(),
        ).survival_saves()
        self.assertEqual(dice.asked, [])
        self.assertTrue(figure.alive)

    def test_a_save_is_due_only_as_deep_as_the_engine_s_own_rule_says(self):
        """Walked down a point at a time: owed exactly where the engine's
        reactions name a penalty for it, and never while it stands."""
        reactions = tarmar_engine_profile().reactions
        owed_at = []
        for body in range(self.wolf.body_maximum, -2 * self.wolf.body_maximum - 1, -1):
            self.bring_the_wolf_to(body=body)
            figure = self.seated_wolf()
            due = save_due(figure)
            self.assertEqual(
                due,
                not figure.conscious
                and reactions.survival_save_penalty(figure) is not None,
                body,
            )
            # And the dashboard asks for one exactly there.
            self.assertEqual(list(self.saves_shown()), [self.wolf_ref] * due, body)
            if due:
                owed_at.append(body)
        self.assertTrue(owed_at)
        # Down at nothing and not yet dying: unconscious, and owes none.
        self.assertLess(max(owed_at), 0)
        self.assertEqual(owed_at, list(range(max(owed_at), min(owed_at) - 1, -1)))


class AMonsterSSaveTest(FallTestCase):
    def engine_alone(self, *faces: int) -> tuple[CombatantState, list[str]]:
        """The engine's own sixth phase on the wolf alone, with these dice
        accepted: the wolf after it, and the engine's lines for its rolls as
        the log writes them."""
        dice = HeldDice([HeldDie(sum(faces), faces)])
        monster = self.seated_wolf()
        told: list[dict] = []
        TurnRunner(
            BattleState(arena_radius=1, combatants=[monster]),
            dice,
            told.append,
            tarmar_engine_profile(),
        ).survival_saves()
        rolls = [line for line in told if line[ENGINE_EVENT_TYPE] == BattleEvent.ROLL]
        return monster, engine_lines(rolls, dice)

    def test_made_it_lives_and_the_line_is_the_engine_s_own(self):
        self.the_wolf_dying()
        monster, lines = self.engine_alone(1, 1, 1)
        self.assertTrue(monster.alive)

        event = self.save(self.wolf_ref, MADE)

        said = words().log
        self.assertEqual(event.kind, KIND_SURVIVAL_SAVE)
        self.assertEqual(
            event.message,
            said.survival_save.format(name=self.wolf.display_name, note=said.save_made),
        )
        # The engine's roll alone: its line for what came of it says what
        # the line itself says (#521).
        self.assertEqual(event.lines, lines)
        self.assertTrue(event.lines)
        self.assertEqual(self.dice.asked, [words().roll.save_purpose])
        self.assertEqual(
            (event.payload[PAYLOAD_FIGURE], event.payload[PAYLOAD_SAVED]),
            (self.wolf.pk, True),
        )
        self.assertEqual(len(event.payload[PAYLOAD_ROLLS]), 1)
        self.assertTrue(event.undoable)
        self.assertFalse(self.wolf_now().is_dead)
        # Still down, and still owing one: the rules ask for a save each turn.
        self.assertTrue(save_due(self.seated_wolf()))

    def test_failed_it_dies_and_its_figure_says_so(self):
        self.the_wolf_dying()
        monster, lines = self.engine_alone(6, 6, 6)
        self.assertFalse(monster.alive)

        event = self.save(self.wolf_ref, FAILED)

        said = words()
        self.assertEqual(
            event.message,
            said.log.survival_save.format(
                name=self.wolf.display_name, note=said.log.save_failed
            ),
        )
        # The engine's roll alone: its line for what came of it says what
        # the line itself says (#521).
        self.assertEqual(event.lines, lines)
        self.assertFalse(event.payload[PAYLOAD_SAVED])
        # A death is not undone.
        self.assertFalse(event.undoable)
        self.assertTrue(self.wolf_now().is_dead)
        figure = self.seated_wolf()
        self.assertFalse(figure.alive)
        fall = self.wolf_card().fall
        assert fall is not None
        self.assertEqual((fall.state, fall.is_dead), (said.combat_panel.dead, True))
        self.assertEqual(self.saves_shown(), {})
        card = self.fighter_card(self.wolf_ref)
        self.assertTrue(card.is_dead)
        self.assertEqual(card.state, said.combat_panel.dead)
        # Its row says it is dead, and prices nothing.
        row = read_exchange(self.fresh(self.wolf_at_kael))
        self.assertEqual(
            row.why_not, said.combat_panel.is_dead.format(name=self.wolf.display_name)
        )

    def test_with_no_roller_handed_in_the_dice_are_the_site_s_roller_s(self):
        self.the_wolf_dying()
        thrown = []
        real = Roller.roll

        def spied(roller, specification, **asked):
            record = real(roller, specification, **asked)
            thrown.append(record)
            return record

        with mock.patch.object(Roller, "roll", spied):
            event = roll_fighter_save(
                self.expedition.pk, self.game_master, self.wolf_ref
            )
        self.assertEqual(len(thrown), 1)
        self.assertEqual(
            event.payload[PAYLOAD_ROLLS][0]["faces"], list(thrown[0].faces)
        )

    def test_one_that_owes_none_rolls_none(self):
        refusal = words().roll.moved_on
        for body in (self.wolf.body_maximum, 0):
            self.bring_the_wolf_to(body=body)
            kinds_before = self.kinds()
            with self.subTest(body=body):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.save(self.wolf_ref, FAILED)
                self.assertEqual(str(refused.exception), refusal)
                self.assertEqual(self.dice.asked, [])
                self.assertEqual(self.kinds(), kinds_before)
        # Nor the dead.
        self.the_wolf_dying()
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(is_dead=True)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.save(self.wolf_ref, FAILED)
        self.assertEqual(str(refused.exception), refusal)

    def test_a_player_rolls_nothing_and_nobody_is_not_found(self):
        self.the_wolf_dying()
        with self.assertRaises(PermissionDenied):
            self.save(self.wolf_ref, MADE, actor=self.player)
        for nobody in ("figure-0", "member-0", "nobody", ""):
            with (
                self.subTest(fighter=nobody),
                self.assertRaises(MovedOn) as refused,
            ):
                self.save(nobody, MADE)
            self.assertEqual(str(refused.exception), words().roll.moved_on)
        self.assertEqual(self.dice.asked, [])


class ACharacterSSaveTest(FallTestCase):
    """A member's, and a person's whose numbers are a character's: the
    record's own save, the sheet's path."""

    def setUp(self):
        super().setUp()
        self.guard = self.a_person("guard")
        self.guard_ref = figure_ref(self.guard.pk)

    def guard_character(self) -> Character:
        return Character.objects.get(pk=self.guard.character_id)

    def guard_dying(self) -> None:
        character = self.guard_character()
        Character.objects.filter(pk=character.pk).update(
            fatigue_damage=character.pools()[0] * 2
        )

    def test_a_person_s_is_rolled_by_their_record_and_written_with_their_figure(self):
        self.guard_dying()
        with survival_save_showing(1, 1, 1):
            event = roll_fighter_save(
                self.expedition.pk, self.game_master, self.guard_ref
            )
        character = self.guard_character()
        self.assertTrue(character.is_alive)
        self.assertEqual(event.kind, KIND_SURVIVAL_SAVE)
        self.assertTrue(event.undoable)
        self.assertEqual(
            {
                key: event.payload[key]
                for key in (PAYLOAD_FIGURE, PAYLOAD_CHARACTER, PAYLOAD_SAVED)
            },
            {
                PAYLOAD_FIGURE: self.guard.pk,
                PAYLOAD_CHARACTER: character.pk,
                PAYLOAD_SAVED: True,
            },
        )
        self.assertEqual(event.payload[PAYLOAD_BEFORE], "")
        self.assertEqual(
            event.payload[PAYLOAD_AFTER], character.last_survival_save_pools
        )
        self.assertTrue(character.last_survival_save_pools)
        self.assertIn(self.guard.display_name, event.message)
        # The line is the sheet's own, as the record's history has it.
        self.assertIn(character.history[-1]["new"], event.message)

    def test_a_person_s_failed_is_a_death_on_their_own_record(self):
        self.guard_dying()
        with survival_save_showing(6, 6, 6):
            event = roll_fighter_save(
                self.expedition.pk, self.game_master, self.guard_ref
            )
        self.assertFalse(self.guard_character().is_alive)
        self.assertFalse(event.undoable)
        self.assertFalse(event.payload[PAYLOAD_SAVED])
        card = self.fighter_card(self.guard_ref)
        self.assertTrue(card.is_dead)

    def test_a_person_s_open_fight_is_closed_before_the_save_is_rolled(self):
        """A save failed is a death, and the dead take no fight line."""
        at_guard = pair(self.expedition.pk, self.wolf_ref, self.guard_ref)
        self.act([*A_HIT, *DAMAGE], at_guard)
        self.assertIsNotNone(Seat.objects.get(figure=self.guard).started_pools)
        self.guard_dying()
        with survival_save_showing(6, 6, 6):
            event = roll_fighter_save(
                self.expedition.pk, self.game_master, self.guard_ref
            )
        character = self.guard_character()
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [character.pk])
        fight_lines = [
            entry
            for entry in character.history
            if self.expedition.name in str(entry.get("new", ""))
        ]
        self.assertEqual(len(fight_lines), 1)

    def test_a_member_s_by_their_reference_is_the_party_panel_s_own_save(self):
        self.kael_dying()
        with survival_save_showing(1, 1, 1):
            event = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        self.assertEqual(event.kind, KIND_SURVIVAL_SAVE)
        self.assertEqual(event.payload[PAYLOAD_CHARACTER], self.kael.pk)
        self.assertNotIn(PAYLOAD_FIGURE, event.payload)
        self.assertTrue(event.undoable)

    def test_one_who_is_not_dying_has_none_to_accept(self):
        for fighter in (self.guard_ref, self.kael_ref):
            kinds_before = self.kinds()
            with self.subTest(fighter=fighter), self.assertRaises(MovedOn):
                roll_fighter_save(self.expedition.pk, self.game_master, fighter)
            self.assertEqual(self.kinds(), kinds_before)


class DeathByTheGameMasterSWordTest(FallTestCase):
    def setUp(self):
        super().setUp()
        self.guard = self.a_person("guard")
        self.guard_ref = figure_ref(self.guard.pk)

    def dead(self, fighter: object, cause: object = "a fall"):
        return falls.mark_dead(self.expedition.pk, self.game_master, fighter, cause)

    def revived(self, fighter: object):
        return falls.revive(self.expedition.pk, self.game_master, fighter)

    def test_a_monster_is_marked_dead_and_brought_back_on_its_figure(self):
        said = words()
        event = self.dead(self.wolf_ref, "  the rockfall ")
        self.assertTrue(self.wolf_now().is_dead)
        self.assertEqual(event.kind, KIND_DEATH)
        self.assertFalse(event.undoable)
        self.assertEqual(
            event.message,
            said.log.death.format(
                name=self.wolf.display_name,
                note=said.log.marked_dead.format(cause="the rockfall"),
            ),
        )
        self.assertEqual(event.payload, {PAYLOAD_FIGURE: self.wolf.pk})
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.dead(self.wolf_ref)
        self.assertEqual(
            str(refused.exception),
            said.refusals.already_dead.format(name=self.wolf.display_name),
        )

        back = self.revived(self.wolf_ref)
        self.assertFalse(self.wolf_now().is_dead)
        self.assertEqual(back.kind, KIND_REVIVE)
        self.assertFalse(back.undoable)
        self.assertEqual(
            back.message,
            said.log.revive.format(
                name=self.wolf.display_name, note=said.log.monster_revived
            ),
        )
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.revived(self.wolf_ref)
        self.assertEqual(
            str(refused.exception),
            said.refusals.not_dead.format(name=self.wolf.display_name),
        )

    def test_a_monster_brought_back_is_as_hurt_as_it_was(self):
        self.the_wolf_dying()
        hurt = (self.wolf_now().fatigue_damage, self.wolf_now().body_damage)
        self.dead(self.wolf_ref)
        self.revived(self.wolf_ref)
        wolf = self.wolf_now()
        self.assertEqual((wolf.fatigue_damage, wolf.body_damage), hurt)
        self.assertTrue(save_due(self.seated_wolf()))

    def test_a_person_s_death_and_return_are_their_character_s_own(self):
        character = Character.objects.get(pk=self.guard.character_id)
        event = self.dead(self.guard_ref, "an arrow")
        character.refresh_from_db()
        self.assertFalse(character.is_alive)
        self.assertIn("an arrow", character.death_cause)
        self.assertFalse(ExpeditionFigure.objects.get(pk=self.guard.pk).is_dead)
        self.assertEqual(
            (event.payload[PAYLOAD_FIGURE], event.payload[PAYLOAD_CHARACTER]),
            (self.guard.pk, character.pk),
        )
        with self.assertRaises(CharacterChangeError):
            self.dead(self.guard_ref)
        back = self.revived(self.guard_ref)
        character.refresh_from_db()
        self.assertTrue(character.is_alive)
        self.assertEqual(back.payload[PAYLOAD_CHARACTER], character.pk)
        with self.assertRaises(CharacterChangeError):
            self.revived(self.guard_ref)

    def test_a_person_s_open_fight_is_closed_before_they_are_marked_dead(self):
        at_guard = pair(self.expedition.pk, self.wolf_ref, self.guard_ref)
        self.act([*A_HIT, *DAMAGE], at_guard)
        event = self.dead(self.guard_ref)
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [self.guard.character_id])

    def test_a_member_by_their_reference_is_the_party_panel_s_own(self):
        event = self.dead(self.kael_ref, "a fall")
        self.assertFalse(Character.objects.get(pk=self.kael.pk).is_alive)
        self.assertEqual(event.payload[PAYLOAD_CHARACTER], self.kael.pk)
        self.revived(self.kael_ref)
        self.assertTrue(Character.objects.get(pk=self.kael.pk).is_alive)

    def test_a_monster_s_cause_is_held_to_the_length_a_record_holds(self):
        """One limit and one sentence for it, the character record's own:
        a member's and a person's get it from the record itself."""
        too_long = "x" * (MAX_DEATH_CAUSE_LENGTH + 1)
        refusal = character_services.death_cause_refusal(too_long)
        self.assertEqual(refusal, too_long_refusal("Cause", MAX_DEATH_CAUSE_LENGTH))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.dead(self.wolf_ref, too_long)
        self.assertEqual(str(refused.exception), refusal)
        for fighter in (self.guard_ref, self.kael_ref):
            with (
                self.subTest(fighter=fighter),
                self.assertRaises(CharacterChangeError) as refused,
            ):
                self.dead(fighter, too_long)
            self.assertEqual(str(refused.exception), refusal)
        self.assertFalse(self.wolf_now().is_dead)
        self.assertNotIn(KIND_DEATH, self.kinds())
        # At the limit, and with spaces around it that are not counted.
        at_the_limit = "y" * MAX_DEATH_CAUSE_LENGTH
        self.assertEqual(character_services.death_cause_refusal(at_the_limit), "")
        event = self.dead(self.wolf_ref, f" {at_the_limit} ")
        self.assertIn(at_the_limit, event.message)

    def test_a_death_wants_its_cause_and_nobody_is_not_found(self):
        refusals = words().refusals
        kinds_before = self.kinds()
        for cause in ("", "   ", None, 7, ["a fall"]):
            for fighter in (self.wolf_ref, self.guard_ref, self.kael_ref):
                with (
                    self.subTest(cause=cause, fighter=fighter),
                    self.assertRaises(ExpeditionRefusal) as refused,
                ):
                    self.dead(fighter, cause)
                self.assertEqual(str(refused.exception), refusals.cause_required)
        for change in (lambda: self.dead("figure-0"), lambda: self.revived("nobody")):
            with self.assertRaises(ExpeditionRefusal) as refused:
                change()
            self.assertEqual(str(refused.exception), refusals.unknown_fighter)
        self.assertEqual(self.kinds(), kinds_before)
        self.assertFalse(self.wolf_now().is_dead)

    def test_a_player_marks_and_revives_nobody(self):
        for change in (
            lambda: falls.mark_dead(
                self.expedition.pk, self.player, self.wolf_ref, "a fall"
            ),
            lambda: falls.revive(self.expedition.pk, self.player, self.wolf_ref),
        ):
            with self.assertRaises(PermissionDenied):
                change()
        self.assertFalse(self.wolf_now().is_dead)


class TheDeadAreSetAgainstNobodyTest(FallTestCase):
    def choose(self, **given: str) -> workbench.WorkbenchReading:
        """Make one choice on the workbench, as a page just drawn would."""
        self.expedition.refresh_from_db()
        mark = workbench.reading(self.expedition, self.game_master).mark
        return workbench.choose(self.expedition.pk, self.game_master, mark, given)

    def test_a_dead_monster_a_dead_person_and_a_dead_member_are_not_paired(self):
        (mate,) = self.stand()
        guard = self.a_person("guard")
        Pairing.objects.all().delete()
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(is_dead=True)
        Character.objects.filter(pk=guard.character_id).update(is_alive=False)
        Character.objects.filter(pk=self.mira.pk).update(is_alive=False)
        living = figure_ref(mate.pk)
        for dead, name in (
            (self.wolf_ref, self.wolf.display_name),
            (figure_ref(guard.pk), guard.display_name),
            (member_ref(self.mira.pk), "Mira"),
        ):
            refusal = words().combat_panel.is_dead.format(name=name)
            # Neither the actor on the workbench nor the target.
            with (
                self.subTest(actor=dead),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.choose(actor=dead)
            self.assertEqual(str(refused.exception), refusal)
            self.choose(actor=living)
            with (
                self.subTest(target=dead),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.choose(actor=living, target=dead)
            self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(Pairing.objects.count(), 0)
        # The living still are, and a monster brought back is again.
        self.assertEqual(
            self.choose(actor=living, target=self.kael_ref).target, self.kael_ref
        )
        falls.revive(self.expedition.pk, self.game_master, self.wolf_ref)
        self.choose(actor=self.wolf_ref)
        self.assertEqual(self.choose(actor=self.wolf_ref, target=living).target, living)

    def test_a_pairing_made_before_a_death_stays_and_says_who_is_dead(self):
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(is_dead=True)
        row = read_exchange(self.fresh(self.wolf_at_kael))
        self.assertEqual(
            row.why_not,
            words().combat_panel.is_dead.format(name=self.wolf.display_name),
        )
        with self.assertRaises(ExpeditionRefusal):
            self.act([*A_HIT, *DAMAGE])
        self.assertEqual(self.dice.asked, [])


class AStalePressTest(FallTestCase):
    """A press from a page the record has left behind does nothing at all."""

    def test_a_character_s_stale_press_makes_no_save_and_closes_no_fight(self):
        """A person's and a member's, through the record: refused before
        the fight is closed, since nothing is to happen at all."""
        guard = self.a_person("guard")
        guard_ref = figure_ref(guard.pk)
        at_guard = pair(self.expedition.pk, self.wolf_ref, guard_ref)
        self.act([*A_HIT, *DAMAGE], at_guard)
        self.act([*A_HIT, *DAMAGE])
        character = Character.objects.get(pk=guard.character_id)
        Character.objects.filter(pk=character.pk).update(
            fatigue_damage=character.pools()[0] * 2
        )
        self.kael_dying()
        with survival_save_showing(1, 1, 1):
            stale = self.saves_shown()
            begin_next_turn(self.expedition.pk, self.game_master, 0)
            for fighter, record, seat in (
                (guard_ref, character.pk, {"figure": guard}),
                (self.kael_ref, self.kael.pk, {"member_id": self.kael.pk}),
            ):
                kinds_before = self.kinds()
                with (
                    self.subTest(fighter=fighter),
                    self.assertRaises(MovedOn) as refused,
                ):
                    due.accept_save(
                        self.expedition.pk, self.game_master, stale[fighter]
                    )
                self.assertEqual(refused.exception.panels, TURN_PANELS)
                self.assertEqual(self.kinds(), kinds_before)
                # The fight the blow opened is still open.
                self.assertIsNotNone(Seat.objects.get(**seat).started_pools)
                self.assertEqual(
                    Character.objects.get(pk=record).last_survival_save_pools, ""
                )


class UndoAndTheFallenTest(FallTestCase):
    def test_a_member_s_save_taken_back_leaves_the_record_as_it_was_before(self):
        self.kael_dying()
        with survival_save_showing(1, 1, 1):
            event = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        kael = Character.objects.get(pk=self.kael.pk)
        left = kael.last_survival_save_pools
        self.assertTrue(left)
        history = len(kael.history)
        self.assertEqual(next_undo(self.expedition), (event, ""))

        line = self.undo()

        self.assertEqual(line.payload[PAYLOAD_UNDONE], event.sequence)
        kael.refresh_from_db()
        self.assertEqual(kael.last_survival_save_pools, "")
        self.assertTrue(kael.is_alive)
        # The history keeps the save, and says it was taken back.
        self.assertEqual(len(kael.history), history + 1)
        self.assertEqual(kael.history[-1]["new"], words().log.save_taken_back)
        self.assertEqual(kael.history[-1]["old"], left)
        event.refresh_from_db()
        self.assertIsNotNone(event.undone_at)

    def test_a_second_save_taken_back_leaves_what_the_first_left(self):
        """The next turn asks for a further save at the same wounds. Taken
        back, the record still holds the first: its pools are what hold a
        player to one save for each state of them."""
        self.kael_dying()
        with survival_save_showing(1, 1, 1):
            first = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
            turn = begin_next_turn(self.expedition.pk, self.game_master, 0)
            second = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        left = first.payload[PAYLOAD_AFTER]
        self.assertTrue(left)
        self.assertEqual(
            (second.payload[PAYLOAD_BEFORE], second.payload[PAYLOAD_AFTER]),
            (left, left),
        )
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], second.sequence)
        self.assertEqual(
            Character.objects.get(pk=self.kael.pk).last_survival_save_pools, left
        )
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], turn.sequence)
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], first.sequence)
        self.assertEqual(
            Character.objects.get(pk=self.kael.pk).last_survival_save_pools, ""
        )

    def test_a_failed_save_is_never_undone_and_seals_what_came_before(self):
        mine = self.wolf_at_kael
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )
        blow = self.act([*A_HIT, *DAMAGE], mine)
        self.kael_dying()
        with survival_save_showing(6, 6, 6):
            save = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        self.assertFalse(save.undoable)
        self.assertFalse(Character.objects.get(pk=self.kael.pk).is_alive)
        self.assertEqual(
            next_undo(self.expedition), (None, words().refusals.undo_sealed)
        )
        blow.refresh_from_db()
        self.assertIsNone(blow.undone_at)

    def test_a_save_taken_back_unseals_nothing_whose_fight_it_closed(self):
        """The save closed Kael's fight, which wrote his history line. Taken
        back, that line still stands, and so the blow before it does."""
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )
        blow = self.act([*A_HIT, *DAMAGE])
        self.kael_dying()
        with survival_save_showing(1, 1, 1):
            save = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        self.assertEqual(save.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], save.sequence)
        self.assertEqual(
            next_undo(self.expedition), (None, words().refusals.undo_sealed)
        )
        blow.refresh_from_db()
        self.assertIsNone(blow.undone_at)

    def test_undo_says_which_line_the_save_taken_back_still_seals_and_why(self):
        """Issue #575, as it was played: a pool set in a fight, the save made
        and taken back. Undo then goes past the pool set, which stands, to an
        older line, and says so though the log's newest line is its own."""
        said = words().log
        older = encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=3
        )
        self.act([*A_HIT, *DAMAGE])
        ExpeditionEvent.objects.filter(
            expedition=self.expedition, sequence__gt=older.sequence
        ).update(undoable=False, kind=KIND_TURN)
        pools = services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=-self.fatigue
        )
        self.assertEqual(undo.offer(self.expedition).passed_over, ())
        with survival_save_showing(1, 1, 1):
            save = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        self.assertEqual(save.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertEqual(undo.offer(self.expedition).passed_over, ())
        self.undo()

        offered = undo.offer(self.expedition)
        self.assertEqual(offered.event, older)
        self.assertEqual(
            offered.passed_over,
            (
                said.undo_passes_over.format(
                    line=heading_of(pools), reason=words().refusals.undo_sealed
                ),
            ),
        )
        self.login_as(self.game_master)
        page = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(escape(offered.passed_over[0]), page)
        self.assertRegex(
            page,
            r'id="expedition-undo"[^>]*aria-describedby="[^"]*expedition-undo-passed-over',
        )

    def test_a_made_save_set_aside_stands_and_seals_what_came_before_it(self):
        """A save made, and changed on the record since: Undo tried on it is
        refused, and the note says so of the save, and of the pool set before
        it that a save of its character stands."""
        said = words().log
        older = encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=3
        )
        pools = services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=-self.fatigue
        )
        with survival_save_showing(1, 1, 1):
            save = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        Character.objects.filter(pk=self.kael.pk).update(last_survival_save_pools="")
        with self.assertRaises(undo.SetAside):
            self.undo()
        save.refresh_from_db()
        self.assertTrue(save.is_final)
        self.assertTrue(Character.objects.get(pk=self.kael.pk).is_alive)
        offered = undo.offer(self.expedition)
        self.assertEqual(offered.event, older)
        self.assertIn(heading_of(save), offered.last_stands)
        self.assertEqual(
            offered.passed_over,
            (
                said.undo_last_stands_why.format(reason=said.undo_passed_set_aside),
                said.undo_passes_over.format(
                    line=heading_of(pools), reason=words().refusals.undo_sealed
                ),
            ),
        )

    def test_a_failed_save_passed_over_says_only_revive_reverses_it(self):
        said = words().log
        self.the_wolf_dying()
        with survival_save_showing(6, 6, 6):
            save = roll_fighter_save(
                self.expedition.pk, self.game_master, self.wolf_ref
            )
        self.assertTrue(save.is_final)
        # The log's last line, which the page has named already.
        self.assertEqual(
            undo.offer(self.expedition).passed_over,
            (said.undo_last_stands_why.format(reason=said.undo_passed_failed_save),),
        )
        # Behind a turn from before Undo took one back.
        keeping_nothing(begin_next_turn(self.expedition.pk, self.game_master, 0))
        self.assertEqual(
            undo.offer(self.expedition).passed_over,
            (
                said.undo_passes_over.format(
                    line=heading_of(save), reason=said.undo_passed_failed_save
                ),
            ),
        )

    def test_a_save_taken_back_no_longer_seals_what_came_before_it(self):
        """With no fight open to close, a made save taken back leaves the
        pool set before it free to be undone in its turn."""
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )
        pools = services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=-self.fatigue
        )
        with survival_save_showing(1, 1, 1):
            save = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        self.assertEqual(save.payload[PAYLOAD_CLOSED], [])
        self.assertEqual(next_undo(self.expedition), (save, ""))
        self.undo()
        self.assertEqual(next_undo(self.expedition), (pools, ""))
        self.undo()
        self.assertEqual(Character.objects.get(pk=self.kael.pk).fatigue_damage, 0)

    def test_a_save_whose_record_has_moved_on_is_set_aside(self):
        self.kael_dying()
        with survival_save_showing(1, 1, 1):
            save = roll_fighter_save(
                self.expedition.pk, self.game_master, self.kael_ref
            )
        Character.objects.filter(pk=self.kael.pk).update(
            last_survival_save_pools="something else"
        )
        with self.assertRaises(SetAside) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_changed_since)
        save.refresh_from_db()
        self.assertIsNone(save.undone_at)
        self.assertFalse(save.undoable)
        self.assertEqual(
            Character.objects.get(pk=self.kael.pk).last_survival_save_pools,
            "something else",
        )

    def test_a_save_is_not_taken_back_for_one_dead_since(self):
        self.kael_dying()
        with survival_save_showing(1, 1, 1):
            roll_fighter_save(self.expedition.pk, self.game_master, self.kael_ref)
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        with self.assertRaises(SetAside) as refused:
            self.undo()
        self.assertEqual(
            str(refused.exception), words().refusals.undo_dead.format(name="Kael")
        )

    def test_a_monster_s_made_save_is_marked_undone_and_nothing_else_moves(self):
        self.the_wolf_dying()
        save = self.save(self.wolf_ref, MADE)
        hurt = (self.wolf_now().fatigue_damage, self.wolf_now().body_damage)
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], save.sequence)
        wolf = self.wolf_now()
        self.assertEqual(
            (wolf.fatigue_damage, wolf.body_damage, wolf.is_dead), (*hurt, False)
        )

    def test_nothing_is_handed_back_to_a_monster_dead_since(self):
        (mate,) = self.stand()
        pairing = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        blow = self.act([*A_HIT, *DAMAGE], pairing)
        mate.refresh_from_db()
        hurt = (mate.fatigue_damage, mate.body_damage)
        self.assertGreater(sum(hurt), 0)
        falls.mark_dead(
            self.expedition.pk, self.game_master, figure_ref(mate.pk), "a fall"
        )
        with self.assertRaises(SetAside) as refused:
            self.undo()
        self.assertEqual(
            str(refused.exception),
            words().refusals.undo_dead.format(name=mate.display_name),
        )
        mate.refresh_from_db()
        self.assertEqual((mate.fatigue_damage, mate.body_damage), hurt)
        self.assertTrue(mate.is_dead)
        blow.refresh_from_db()
        self.assertFalse(blow.undoable)

    def test_a_monster_s_save_is_not_taken_back_once_it_is_dead_or_gone(self):
        self.the_wolf_dying()
        self.save(self.wolf_ref, MADE)
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(is_dead=True)
        with self.assertRaises(SetAside) as refused:
            self.undo()
        self.assertEqual(
            str(refused.exception),
            words().refusals.undo_dead.format(name=self.wolf.display_name),
        )
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(is_dead=False)
        begin_next_turn(self.expedition.pk, self.game_master, 0)
        self.save(self.wolf_ref, MADE)
        keeping_nothing(
            encounters.remove_figure(self.expedition.pk, self.game_master, self.wolf.pk)
        )
        with self.assertRaises(SetAside) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_changed_since)
