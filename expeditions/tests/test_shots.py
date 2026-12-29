"""Shots and throws on the combat table (tarmar-studio #427, slice 10).

A MISSILE ATTACK and ONE LAST SHOT are resolved here as a blow is: the
engine's own turn runner on the pairing's table, with the site's dice or
dice stated at the table. What a shot leaves behind is kept on the seats: a
crossbow to reload, a last shot spent, a weapon thrown and lying at the
target's feet. Next turn takes the engine's own start-of-turn step for
missiles. No number here is written down: each is the engine's, read at run
time, so the tests hold under any canon.
"""

import itertools
import re
from collections.abc import Callable

from django.test import SimpleTestCase
from django.utils.html import escape
from tarmar_engine import hexes, weapons
from tarmar_engine.state import BattleState, CombatantState

from battle.persistence import TARMAR_PROFILE
from battle.turn_menu import player_menu
from characters.models import Character
from expeditions import combat, encounters, table, undo, workbench
from expeditions.combat import (
    ATTACKER_ID,
    TARGET_ID,
    Exchange,
    figure_ref,
    lay_pairing,
    read_exchange,
)
from expeditions.dice import Owed
from expeditions.log_entries import heading_of
from expeditions.models import (
    ARC_FRONT,
    ARC_REAR,
    ARC_SIDE,
    ARCS,
    KIND_READIED,
    KIND_TURN,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.panels import HAPPENED_PANELS, PANEL_COMBAT, PANEL_LOG
from expeditions.resolve import PAYLOAD_ENGINE, PAYLOAD_OPTION, ROLL_STATED, ROLLS
from expeditions.seating import (
    DEFENDING,
    LAST_SHOT_SPENT,
    PRONE,
    WEAPON,
    seated,
    weapon_kept,
)
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import (
    begin_next_turn,
    hold_total,
    keeping_nothing,
    pair,
    press_undo,
    ready_on_the_workbench,
    set_facts,
)
from .test_resolve import A_HIT, A_MISS, DAMAGE, Named, ResolveTestCase
from .test_stated import StatedTestCase

#: The engine's names for the two shots.
MISSILE_ATTACK = "MISSILE ATTACK"
ONE_LAST_SHOT = "ONE LAST SHOT"
#: The purpose the engine gives every attack roll.
ATTACK_PURPOSE = "attack"


def offered(pairing: Pairing) -> set[str]:
    """The engine's names for the options a pairing's row lists now."""
    pairing = Pairing.objects.get(pk=pairing.pk)
    attacker = seated(pairing.attacker, ATTACKER_ID)
    target = seated(pairing.target, TARGET_ID)
    laid = lay_pairing(pairing, attacker, target)
    return {option.name for option in combat.menu_for(laid, attacker)}


def resolvable(row: Exchange) -> bool:
    """Whether Resolve takes the attack a pairing's line prices: there is a
    blow or a shot to price from where the figures stand, and it is not a
    charge moved at the table first (``Exchange.table_note``)."""
    return bool(row.line) and not row.table_note


class ShotsTestCase(ResolveTestCase):
    """Kael set against the wolf, whatever Kael holds."""

    def setUp(self):
        super().setUp()
        self.kael_at_wolf = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)

    def kael_holds(self, item_id: str, **fields: int) -> None:
        """Kael with one weapon in hand, and any attribute named."""
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": item_id, "quantity": 1}], **fields
        )
        self.kael.refresh_from_db()

    def at_range(self, pairing: Pairing, hexes_away: int | None) -> Pairing:
        """State a pairing's range, as its form would."""
        set_facts(
            pairing.pk,
            arc="front",
            range_hexes="" if hexes_away is None else str(hexes_away),
            modifier=0,
        )
        return self.fresh(pairing)

    def kael_seated(self):
        """Kael as the table holds him now."""
        return seated(Seat.objects.get(member=self.kael), ATTACKER_ID)

    def kael_seat(self) -> Seat:
        return Seat.objects.get(member=self.kael)

    def wolf_seat(self) -> Seat:
        return Seat.objects.get(figure=self.wolf)

    def offered(self, pairing: Pairing) -> set[str]:
        return offered(pairing)

    def an_old_turn(self) -> None:
        """Begin a turn, its line as one from before Undo took them back: it
        stands, and Undo passes over it."""
        self.next_turn()
        keeping_nothing(self.expedition.events.filter(kind=KIND_TURN).last())

    def shown_undo_now(self) -> int:
        offered = self.shown_undo()
        assert offered is not None
        return offered


class ARangedShotTest(ShotsTestCase):
    def test_the_range_penalty_on_the_line_is_the_engine_s_at_several_distances(self):
        """For a bow and for a weapon thrown, each priced by the engine's own
        table for it; and the shot resolved is laid at the pairing's range,
        rolled against the row's numbers."""
        for item_id, penalty in (
            ("longbow", hexes.missile_range_penalty),
            ("dagger", hexes.thrown_range_penalty),
        ):
            self.kael_holds(item_id)
            nearest = read_exchange(self.at_range(self.kael_at_wolf, 2))
            assert nearest.bonus is not None
            for distance in (2, 3, 5, 8, 12):
                with self.subTest(weapon=item_id, distance=distance):
                    pairing = self.at_range(self.kael_at_wolf, distance)
                    row = read_exchange(pairing)
                    self.assertIn(MISSILE_ATTACK, self.offered(pairing))
                    self.assertTrue(resolvable(row))
                    self.assertEqual(row.table_note, "")
                    assert row.bonus is not None
                    self.assertEqual(
                        row.bonus - nearest.bonus, penalty(distance) - penalty(2)
                    )
                    event = self.act(A_MISS, pairing)
                    (action,) = [
                        told
                        for told in event.payload[PAYLOAD_ENGINE]
                        if told["event_type"] == "action"
                    ]
                    self.assertEqual(event.payload[PAYLOAD_OPTION], MISSILE_ATTACK)
                    self.assertEqual(action["payload"]["distance"], distance)
                    self.assertEqual(action["payload"]["to_hit_bonus"], row.bonus)
                    self.assertEqual(
                        action["payload"]["target_number"], row.target_number
                    )
                    # A dagger thrown is in the wolf's hex now: back in hand
                    # for the next distance.
                    Seat.objects.update(table_state={}, ground_weapons=[])

    def test_a_shot_hits_as_the_engine_says_and_wounds_the_target(self):
        self.kael_holds("longbow")
        pairing = self.at_range(self.kael_at_wolf, 6)
        dice = [*A_HIT, *DAMAGE]
        _shooter, wolf, engine_events = self.engine_alone(dice, pairing)
        event = self.act(dice, pairing)
        self.assertEqual(event.lines, [told["message"] for told in engine_events])
        figure = self.wolf_seat().figure
        assert figure is not None
        self.assertEqual(figure.current_fatigue, wolf.fatigue)
        self.assertEqual(figure.current_body, wolf.body)


class AQuickArcherTest(ShotsTestCase):
    """A bow in quick enough hands looses twice on one MISSILE ATTACK."""

    def setUp(self):
        super().setUp()
        self.kael_holds("longbow")
        bow = self.kael_seated().weapon
        assert bow.double_shot_dex, "the canon's longbow has a second shot"
        self.kael_holds("longbow", dexterity=bow.double_shot_dex + 2)
        kael = self.kael_seated()
        assert weapons.shots_per_turn(kael.weapon, kael.adjusted_dexterity) == 2
        self.shooting = self.at_range(self.kael_at_wolf, 6)

    def test_rolled_here_the_action_looses_twice_as_the_engine_does(self):
        dice = [*A_HIT, *DAMAGE, *A_MISS]
        _shooter, wolf, engine_events = self.engine_alone(dice, self.shooting)
        event = self.act(dice, self.shooting)
        self.assertEqual(self.dice.asked, [ATTACK_PURPOSE, "damage", ATTACK_PURPOSE])
        self.assertEqual(event.lines, [told["message"] for told in engine_events])
        attacks = [
            told
            for told in event.payload[PAYLOAD_ENGINE]
            if told["event_type"] == "action"
        ]
        self.assertEqual(len(attacks), 2)
        figure = self.wolf_seat().figure
        assert figure is not None
        self.assertEqual(
            (figure.current_fatigue, figure.current_body), (wolf.fatigue, wolf.body)
        )


class AQuickArcherStatedTest(StatedTestCase):
    def setUp(self):
        super().setUp()
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": "longbow", "quantity": 1}]
        )
        bow = seated(Seat.objects.get(member=self.kael), ATTACKER_ID).weapon
        assert bow.double_shot_dex, "the canon's longbow has a second shot"
        Character.objects.filter(pk=self.kael.pk).update(
            dexterity=bow.double_shot_dex + 2
        )
        set_facts(
            self.mine.pk,
            arc="front",
            range_hexes="6",
            modifier=0,
        )

    def test_the_action_asks_for_the_second_shot_s_d20_as_a_die_of_its_own(self):
        first = read_exchange(self.fresh(self.mine))
        assert first.owed is not None
        self.assertTrue(resolvable(first))
        self.assertEqual((first.owed.dice, first.owed.purpose), ("1d20", "attack"))

        owed = self.state(2)

        second_shot = words().combat_panel.second_shot_purpose.format(
            purpose=ATTACK_PURPOSE
        )
        self.assertEqual((owed.dice, owed.purpose), ("1d20", second_shot))
        row = read_exchange(self.fresh(self.mine))
        self.assertEqual(row.owed, owed)
        self.assertEqual(row.asked_mark, f"1d20,{second_shot}")
        self.assertEqual(self.held(), [2])

        event = self.state(2)

        self.assertEqual(
            [roll["purpose"] for roll in event.payload[ROLLS]],
            [ATTACK_PURPOSE, ATTACK_PURPOSE],
        )
        self.assertTrue(all(roll[ROLL_STATED] for roll in event.payload[ROLLS]))
        self.assertEqual(self.held(), [])

    def test_a_second_shot_that_hits_asks_for_its_own_damage_by_name(self):
        hit = self.a_hit()
        self.state(2)
        owed = self.state(hit)
        self.assertEqual(
            owed.purpose,
            words().combat_panel.second_shot_purpose.format(purpose="damage"),
        )


class AThrownWeaponTest(ShotsTestCase):
    def setUp(self):
        super().setUp()
        self.kael_holds("dagger")
        self.dagger = self.kael_seated().weapon
        assert self.dagger.is_thrown
        self.throwing = self.at_range(self.kael_at_wolf, 3)

    def test_it_lies_at_the_target_s_feet_and_the_thrower_is_bare_handed(self):
        _thrower, _wolf, _told = self.engine_alone(A_MISS, self.throwing)
        self.act(A_MISS, self.throwing)

        self.assertEqual(self.wolf_seat().ground_weapons, [weapon_kept(self.dagger)])
        self.assertEqual(self.kael_seat().ground_weapons, [])
        self.assertEqual(self.kael_seat().table_state[WEAPON]["item_id"], "")
        kael = self.kael_seated()
        self.assertEqual((kael.weapon.item_id, kael.weapon_skill_level), ("", 0))
        # With nothing in hand, nothing to throw: no shot is offered now.
        self.assertNotIn(MISSILE_ATTACK, self.offered(self.throwing))
        # The wolf's hex holds it on every table the wolf is laid on.
        wolf_at_kael = self.fresh(self.wolf_at_kael)
        wolf = seated(wolf_at_kael.attacker, ATTACKER_ID)
        laid = lay_pairing(wolf_at_kael, wolf, seated(wolf_at_kael.target, TARGET_ID))
        self.assertEqual(
            [
                (lying.weapon, lying.position in wolf.footprint)
                for lying in laid.state.ground_weapons
            ],
            [(self.dagger, True)],
        )
        # Kael's record is untouched: the dagger is his still.
        self.assertEqual(
            Character.objects.get(pk=self.kael.pk).equipment[0]["item_id"],
            self.dagger.item_id,
        )

    def test_undo_puts_it_back_in_the_hand(self):
        self.act(A_MISS, self.throwing)
        undo.undo(self.expedition.pk, self.game_master, self.shown_undo_now())
        self.assertEqual(self.kael_seat().table_state, {})
        self.assertEqual(self.wolf_seat().ground_weapons, [])
        self.assertEqual(self.kael_seated().weapon, self.dagger)
        self.assertIn(MISSILE_ATTACK, self.offered(self.throwing))


class CrossbowTestCase(ShotsTestCase):
    """Kael with a crossbow shoots the wolf four hexes off. The wolf's own
    pairing with Kael is taken off: it cannot be at his throat and four
    hexes away at once."""

    def setUp(self):
        super().setUp()
        combat.unpair(self.expedition.pk, self.game_master, self.wolf_at_kael.pk)
        self.kael_holds("light_crossbow")
        kael = self.kael_seated()
        self.cycle = weapons.reload_cycle(kael.weapon, kael.adjusted_dexterity)
        assert self.cycle > 1, "Kael's crossbow takes turns to reload"
        self.shooting = self.at_range(self.kael_at_wolf, 4)

    def reload_left(self) -> int:
        return self.kael_seat().table_state[WEAPON]["reload_turns_left"]


class ACrossbowTest(CrossbowTestCase):
    def test_it_is_offered_no_shot_until_its_turns_have_passed(self):
        self.act(A_MISS, self.shooting)
        self.assertEqual(self.reload_left(), self.cycle)
        for turn in range(1, self.cycle):
            with self.subTest(turns_passed=turn - 1):
                row = read_exchange(self.fresh(self.shooting))
                self.assertNotIn(MISSILE_ATTACK, offered(self.shooting))
                self.assertFalse(resolvable(row))
                with self.assertRaises(ExpeditionRefusal):
                    self.act(A_MISS, self.shooting)
            self.next_turn()
            self.assertEqual(self.reload_left(), self.cycle - turn)
        self.assertNotIn(MISSILE_ATTACK, offered(self.shooting))
        self.next_turn()
        # Loaded: nothing is left for the table to remember, and it shoots.
        self.assertEqual(self.kael_seat().table_state, {})
        self.assertTrue(resolvable(read_exchange(self.fresh(self.shooting))))
        self.act(A_MISS, self.shooting)

    def test_it_loads_while_a_foe_beside_him_keeps_him_from_shooting(self):
        """A second wolf at Kael's throat: engaged, he is offered no shot,
        and his crossbow comes nearer loaded all the same, as the engine has
        it."""
        self.act(A_MISS, self.shooting)
        (other_wolf,) = self.stand()
        at_his_throat = pair(
            self.expedition.pk,
            figure_ref(other_wolf.pk),
            self.kael_ref,
        )
        for turn in range(1, self.cycle + 1):
            self.next_turn()
            self.assertNotIn(MISSILE_ATTACK, offered(self.shooting))
            self.assertFalse(resolvable(read_exchange(self.fresh(self.shooting))))
        self.assertEqual(self.kael_seat().table_state, {})
        combat.unpair(self.expedition.pk, self.game_master, at_his_throat.pk)
        self.assertTrue(resolvable(read_exchange(self.fresh(self.shooting))))

    def test_undo_of_the_shot_unloads_nothing(self):
        self.act(A_MISS, self.shooting)
        undo.undo(self.expedition.pk, self.game_master, self.shown_undo_now())
        self.assertEqual(self.kael_seat().table_state, {})
        self.assertTrue(resolvable(read_exchange(self.fresh(self.shooting))))

    def test_undo_after_a_turn_hands_back_a_loaded_crossbow(self):
        """The step of a turn from before Undo took one back follows from the
        shot, so it goes with it."""
        self.act(A_MISS, self.shooting)
        self.an_old_turn()
        self.assertEqual(self.reload_left(), self.cycle - 1)
        undone = undo.undo(self.expedition.pk, self.game_master, self.shown_undo_now())
        self.assertEqual(self.kael_seat().table_state, {})
        self.assertTrue(resolvable(read_exchange(self.fresh(self.shooting))))
        left = words().log.undo_left_table.format(name="Kael")
        self.assertNotIn(left, undone.lines)

    def test_the_turn_taken_back_the_reload_is_where_it_was(self):
        self.act(A_MISS, self.shooting)
        before = self.kael_seat().table_state
        self.next_turn()
        self.assertEqual(self.reload_left(), self.cycle - 1)
        undone = press_undo(self.expedition.pk, self.game_master)
        self.assertEqual(undone.lines, [])
        self.assertEqual(self.reload_left(), self.cycle)
        self.assertEqual(self.kael_seat().table_state, before)
        # And the shot itself goes with the next press.
        press_undo(self.expedition.pk, self.game_master)
        self.assertEqual(self.kael_seat().table_state, {})

    def test_the_turn_taken_back_a_reload_set_since_is_left_and_said(self):
        self.act(A_MISS, self.shooting)
        self.next_turn()
        seat = self.kael_seat()
        changed = {**seat.table_state[WEAPON], "reload_turns_left": 0, "stressed": True}
        seat.table_state = {WEAPON: changed}
        seat.save(update_fields=["table_state"])
        undone = press_undo(self.expedition.pk, self.game_master)
        self.assertEqual(
            undone.lines, [words().log.undo_left_table.format(name="Kael")]
        )
        self.assertEqual(self.kael_seat().table_state, {WEAPON: changed})

    def test_a_weapon_changed_since_by_something_else_is_left_and_said(self):
        """After such a turn, the seat's weapon is set otherwise than any turn
        made it (here by hand, as another page would): the undo leaves it,
        and its line says so."""
        self.act(A_MISS, self.shooting)
        self.an_old_turn()
        seat = self.kael_seat()
        changed = {**seat.table_state[WEAPON], "reload_turns_left": 0, "stressed": True}
        seat.table_state = {WEAPON: changed}
        seat.save(update_fields=["table_state"])
        undone = undo.undo(self.expedition.pk, self.game_master, self.shown_undo_now())
        self.assertEqual(self.kael_seat().table_state, {WEAPON: changed})
        self.assertIn(words().log.undo_left_table.format(name="Kael"), undone.lines)


class ACrossbowStatedTest(StatedTestCase):
    """Kael's crossbow, shot and reloading: a total stated for it is
    refused, and nothing is written."""

    def setUp(self):
        super().setUp()
        combat.unpair(self.expedition.pk, self.game_master, self.wolf_at_kael.pk)
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": "light_crossbow", "quantity": 1}]
        )
        set_facts(
            self.mine.pk,
            arc="front",
            range_hexes="4",
            modifier=0,
        )
        self.drawn_before = ready_on_the_workbench(
            self.expedition.pk, self.game_master, self.mine.pk
        )
        assert self.drawn_before.exchange is not None
        self.assertEqual(self.drawn_before.exchange.asked_mark, "1d20,attack")
        self.act(A_MISS, self.mine)

    def test_the_page_drawn_now_shows_no_box_and_a_total_is_refused(self):
        """With no shot loaded, what the engine offers Kael at the wolf is a
        charge into close, which is moved at the table: the workbench offers
        it as played there."""
        row = read_exchange(self.fresh(self.mine))
        self.assertIsNone(row.owed)
        self.assertEqual(row.asked_mark, "")
        self.assertEqual(row.table_note, words().combat_panel.charge_note)
        self.assert_refused(words().workbench.played_at_the_table, 15)

    def test_a_page_drawn_before_the_shot_has_moved_on(self):
        self.assert_drawn_before_refused(self.drawn_before)


class ReadyToShootAgainTest(CrossbowTestCase):
    """The Game Master's word lifts the reload: the crossbow is loaded, the
    line written, and Undo takes it back."""

    def kael_card(self) -> combat.FighterCard:
        (card,) = (
            card
            for card in combat.combat_table(self.expedition).party
            if card.ref == self.kael_ref
        )
        return card

    def make_ready(self, seen: object) -> ExpeditionEvent:
        return combat.make_ready(
            self.expedition.pk, self.game_master, self.kael_ref, seen
        )

    def test_the_card_says_how_long_the_reload_has_left_and_offers_the_word(self):
        self.assertIsNone(self.kael_card().ready)
        self.act(A_MISS, self.shooting)
        card = self.kael_card()
        self.assertIn(
            words().combat_panel.reloading.format(turns=self.cycle), card.chips
        )
        assert card.ready is not None
        self.assertEqual(card.ready.label, words().combat_panel.ready_button)
        self.assertEqual(card.ready.seen, combat.ready_mark(self.kael_seated()))

    def test_the_word_loads_the_crossbow_and_writes_its_line(self):
        self.act(A_MISS, self.shooting)
        ready = self.kael_card().ready
        assert ready is not None
        line = self.make_ready(ready.seen)
        self.assertEqual(line.kind, KIND_READIED)
        self.assertEqual(line.message, words().log.readied.format(name="Kael"))
        self.assertEqual(self.kael_seat().table_state, {})
        self.assertIsNone(self.kael_card().ready)
        self.assertEqual(self.kael_card().chips, ())
        self.assertTrue(resolvable(read_exchange(self.fresh(self.shooting))))

    def test_undo_puts_the_reload_back(self):
        self.act(A_MISS, self.shooting)
        ready = self.kael_card().ready
        assert ready is not None
        line = self.make_ready(ready.seen)
        self.assertEqual(self.shown_undo_now(), line.sequence)
        undone = undo.undo(self.expedition.pk, self.game_master, line.sequence)
        self.assertEqual(undone.lines, [])
        self.assertEqual(self.reload_left(), self.cycle)
        self.assertFalse(resolvable(read_exchange(self.fresh(self.shooting))))

    def test_once_a_turn_has_begun_the_word_is_set_aside_and_stands(self):
        """The turn would have brought the reload on by one had the word not
        loaded it: Undo cannot say by how much, so it takes nothing back."""
        self.act(A_MISS, self.shooting)
        ready = self.kael_card().ready
        assert ready is not None
        line = self.make_ready(ready.seen)
        self.an_old_turn()
        with self.assertRaises(undo.SetAside) as refused:
            undo.undo(self.expedition.pk, self.game_master, line.sequence)
        self.assertEqual(
            str(refused.exception),
            words().refusals.undo_readied_turn_passed.format(name="Kael"),
        )
        self.assertEqual(self.kael_seat().table_state, {})
        line.refresh_from_db()
        self.assertFalse(line.undoable)
        self.assertIsNone(line.undone_at)
        # Undo's note on it (#575) claims no change and no death: neither was.
        said = words().log
        self.assertIn(
            said.undo_passes_over.format(
                line=heading_of(line), reason=said.undo_passed_set_aside
            ),
            undo.offer(self.expedition).passed_over,
        )

    def test_undo_after_the_reload_changed_since_leaves_it_and_says_so(self):
        self.act(A_MISS, self.shooting)
        ready = self.kael_card().ready
        assert ready is not None
        line = self.make_ready(ready.seen)
        self.act(A_MISS, self.shooting)
        # The newer shot is set aside, so Undo reaches the word.
        type(line).objects.filter(expedition=self.expedition).exclude(
            pk=line.pk
        ).update(undoable=False)
        undone = undo.undo(self.expedition.pk, self.game_master, line.sequence)
        self.assertEqual(
            undone.lines, [words().log.undo_left_table.format(name="Kael")]
        )
        self.assertEqual(self.reload_left(), self.cycle)

    def test_undo_once_the_table_is_cleared_sets_the_line_aside(self):
        self.act(A_MISS, self.shooting)
        ready = self.kael_card().ready
        assert ready is not None
        line = self.make_ready(ready.seen)
        self.kael_seat().delete()
        with self.assertRaises(undo.SetAside):
            undo.undo(self.expedition.pk, self.game_master, line.sequence)

    def test_with_nothing_to_make_ready_it_is_refused_and_writes_nothing(self):
        kinds = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.make_ready(combat.ready_mark(self.kael_seated()))
        self.assertEqual(
            str(refused.exception),
            words().refusals.ready_nothing.format(name="Kael"),
        )
        self.assertEqual(self.kinds(), kinds)
        # Nor is a seat left behind for a fighter who had none.
        (loose,) = self.stand()
        loose_ref = figure_ref(loose.pk)
        with self.assertRaises(ExpeditionRefusal):
            combat.make_ready(self.expedition.pk, self.game_master, loose_ref, "0,0")
        self.assertFalse(Seat.objects.filter(figure=loose).exists())

    def test_a_card_drawn_before_the_reload_moved_on_is_refused(self):
        self.act(A_MISS, self.shooting)
        ready = self.kael_card().ready
        assert ready is not None
        self.next_turn()
        kinds = self.kinds()
        with self.assertRaises(MovedOn) as refused:
            self.make_ready(ready.seen)
        self.assertEqual(
            str(refused.exception),
            words().refusals.ready_moved_on.format(name="Kael"),
        )
        self.assertEqual(self.reload_left(), self.cycle - 1)
        self.assertEqual(self.kinds(), kinds)

    def test_the_card_s_button_sends_what_it_shows_and_answers_with_the_line(self):
        self.act(A_MISS, self.shooting)
        self.login_as(self.game_master)
        page = self.client.get(self.url("dashboard")).content.decode()
        form = re.search(
            rf'<form method="post" action="{self.url("make_ready")}"[^>]*>.*?</form>',
            page,
            re.S,
        )
        assert form is not None, "Kael's card offers the word"
        fields = dict(re.findall(r'name="([^"]*)" value="([^"]*)"', form.group(0)))
        self.assertEqual(fields["fighter"], self.kael_ref)
        response = self.post_json(self.url("make_ready"), fields)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.get(kind=KIND_READIED)
        self.assertEqual(tuple(answer["panels"]), HAPPENED_PANELS)
        self.assertIn(escape(line.message), answer["panels"][PANEL_LOG])
        self.assertNotIn(self.url("make_ready"), answer["panels"][PANEL_COMBAT])
        self.assertEqual(self.kael_seat().table_state, {})


class OneLastShotTest(ShotsTestCase):
    """An archer beside an armed foe has one last shot an engagement, back
    only after a turn begun disengaged."""

    def setUp(self):
        super().setUp()
        self.archer = self.a_person("archer")
        self.archer_ref = figure_ref(self.archer.pk)
        self.at_kael = pair(self.expedition.pk, self.archer_ref, self.kael_ref)
        row = read_exchange(self.at_kael)
        assert ONE_LAST_SHOT in row.line or ONE_LAST_SHOT in self.offered(
            self.at_kael
        ), "the engine offers the archer, engaged, a last shot"

    def archer_seat(self) -> Seat:
        return Seat.objects.get(figure=self.archer)

    def last_shot(self):
        return self.act(A_MISS, self.at_kael, letter="l")

    def test_spent_it_is_not_offered_until_a_turn_begins_disengaged(self):
        self.last_shot()
        self.assertTrue(self.archer_seat().table_state[LAST_SHOT_SPENT])
        self.assertNotIn(ONE_LAST_SHOT, self.offered(self.at_kael))
        # Still beside Kael, still engaged: a turn does not give it back.
        self.next_turn()
        self.assertTrue(self.archer_seat().table_state[LAST_SHOT_SPENT])
        self.assertNotIn(ONE_LAST_SHOT, self.offered(self.at_kael))
        with self.assertRaises(ExpeditionRefusal):
            self.last_shot()
        # Stepped away, the next turn begins disengaged, and back beside
        # Kael the archer has it again.
        self.at_range(self.at_kael, 3)
        self.next_turn()
        self.assertNotIn(LAST_SHOT_SPENT, self.archer_seat().table_state)
        self.at_range(self.at_kael, None)
        self.assertIn(ONE_LAST_SHOT, self.offered(self.at_kael))

    def test_it_is_the_engine_that_says_who_engages(self):
        """Hand to hand with Kael, but at his back: Kael's front does not
        reach the archer, so the engine reads the archer's turn as begun
        disengaged."""
        self.last_shot()
        set_facts(
            self.at_kael.pk,
            arc="rear",
            range_hexes="",
            modifier=0,
        )
        self.next_turn()
        self.assertNotIn(LAST_SHOT_SPENT, self.archer_seat().table_state)

    def test_engaged_as_the_target_of_another_s_pairing_too(self):
        """A wolf set against the archer, face to face, keeps the archer
        engaged though the archer's own pairing is at a range."""
        self.last_shot()
        self.at_range(self.at_kael, 3)
        (wolf,) = self.stand()
        pair(self.expedition.pk, figure_ref(wolf.pk), self.archer_ref)
        self.next_turn()
        self.assertTrue(self.archer_seat().table_state[LAST_SHOT_SPENT])

    def test_kael_set_back_against_it_stands_where_its_own_pairing_says(self):
        """Kael paired back at the archer takes the range of the archer's
        pairing at him: the two are three hexes apart both ways, so nobody
        holds the archer and its next turn gives the last shot back."""
        self.last_shot()
        self.at_range(self.at_kael, 3)
        back = pair(self.expedition.pk, self.kael_ref, self.archer_ref)
        self.assertEqual(back.range_hexes, 3)
        self.next_turn()
        self.assertNotIn(LAST_SHOT_SPENT, self.archer_seat().table_state)

    def test_nobody_who_cannot_be_seated_engages(self):
        """A guard face to face with the archer keeps it engaged; once the
        guard's character is deleted, the guard cannot be laid on the table,
        and the archer's turn begins disengaged."""
        self.last_shot()
        self.at_range(self.at_kael, 3)
        guard = self.a_person("guard")
        pair(self.expedition.pk, figure_ref(guard.pk), self.archer_ref)
        self.next_turn()
        self.assertTrue(self.archer_seat().table_state[LAST_SHOT_SPENT])
        assert guard.character_id is not None
        Character.objects.filter(pk=guard.character_id).update(is_deleted=True)
        self.next_turn()
        self.assertNotIn(LAST_SHOT_SPENT, self.archer_seat().table_state)

    def test_one_who_cannot_be_seated_lets_go_of_its_stances_alone(self):
        """A deleted character cannot be laid on any table: its seat lets go
        of the turn's stances, as the engine does, and keeps the rest."""
        self.last_shot()
        seat = self.archer_seat()
        seat.table_state = {**seat.table_state, DEFENDING: True}
        seat.save(update_fields=["table_state"])
        assert self.archer.character_id is not None
        Character.objects.filter(pk=self.archer.character_id).update(is_deleted=True)
        self.next_turn()
        self.assertEqual(self.archer_seat().table_state, {LAST_SHOT_SPENT: True})

    def test_the_game_master_s_word_gives_it_back(self):
        self.last_shot()
        self.assertTrue(self.archer_seat().table_state[LAST_SHOT_SPENT])
        (card,) = (
            card
            for card in combat.combat_table(self.expedition).others
            if card.ref == self.archer_ref
        )
        self.assertIn(words().combat_panel.last_shot_spent, card.chips)
        assert card.ready is not None
        combat.make_ready(
            self.expedition.pk, self.game_master, self.archer_ref, card.ready.seen
        )
        self.assertNotIn(LAST_SHOT_SPENT, self.archer_seat().table_state)
        self.assertIn(ONE_LAST_SHOT, self.offered(self.at_kael))

    def test_the_turn_taken_back_the_last_shot_is_spent_again(self):
        """The turn begun disengaged gave it back by the rules."""
        self.last_shot()
        self.assertIn(LAST_SHOT_SPENT, self.archer_seat().table_state)
        self.at_range(self.at_kael, 3)
        self.next_turn()
        self.assertNotIn(LAST_SHOT_SPENT, self.archer_seat().table_state)
        press_undo(self.expedition.pk, self.game_master)
        self.assertIn(LAST_SHOT_SPENT, self.archer_seat().table_state)

    def test_the_word_stands_once_a_turn_has_begun_disengaged(self):
        """Made ready, then stepped away: the turn begun disengaged gives the
        last shot back by the rules. Undo would spend it again, so the line
        is set aside and the archer keeps it."""
        self.last_shot()
        line = combat.make_ready(
            self.expedition.pk,
            self.game_master,
            self.archer_ref,
            combat.ready_mark(seated(self.archer_seat(), ATTACKER_ID)),
        )
        self.at_range(self.at_kael, 3)
        self.an_old_turn()
        with self.assertRaises(undo.SetAside):
            undo.undo(self.expedition.pk, self.game_master, line.sequence)
        self.assertNotIn(LAST_SHOT_SPENT, self.archer_seat().table_state)
        self.at_range(self.at_kael, None)
        self.assertIn(ONE_LAST_SHOT, self.offered(self.at_kael))

    def test_the_word_is_refused_for_one_out_of_the_fight(self):
        self.last_shot()
        mark = combat.ready_mark(seated(self.archer_seat(), ATTACKER_ID))
        assert self.archer.character_id is not None
        Character.objects.filter(pk=self.archer.character_id).update(
            is_alive=False, death_cause="an arrow"
        )
        (card,) = (
            card
            for card in combat.combat_table(self.expedition).others
            if card.ref == self.archer_ref
        )
        self.assertIsNone(card.ready)
        kinds = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            combat.make_ready(
                self.expedition.pk, self.game_master, self.archer_ref, mark
            )
        self.assertEqual(
            str(refused.exception),
            words().refusals.ready_while_down.format(name=self.archer.display_name),
        )
        self.assertEqual(self.kinds(), kinds)
        self.assertTrue(self.archer_seat().table_state[LAST_SHOT_SPENT])

    def test_the_word_is_refused_for_one_who_cannot_be_seated(self):
        self.last_shot()
        assert self.archer.character_id is not None
        Character.objects.filter(pk=self.archer.character_id).update(is_deleted=True)
        with self.assertRaises(ExpeditionRefusal) as refused:
            combat.make_ready(
                self.expedition.pk, self.game_master, self.archer_ref, "0,1"
            )
        self.assertEqual(
            str(refused.exception),
            words().refusals.not_seated.format(name=self.archer.display_name),
        )

    def test_undo_gives_the_last_shot_back(self):
        self.last_shot()
        undo.undo(self.expedition.pk, self.game_master, self.shown_undo_now())
        self.assertNotIn(LAST_SHOT_SPENT, self.archer_seat().table_state)
        self.assertIn(ONE_LAST_SHOT, self.offered(self.at_kael))


class ThePricedAttackTest(ShotsTestCase):
    """Kael with a bow, hand to hand with the wolf: the row prices a blow in
    close until another attack is chosen, and names whichever it prices as
    the engine does, beside its letter."""

    def setUp(self):
        super().setUp()
        self.kael_holds("longbow")
        self.close = self.at_range(self.kael_at_wolf, None)
        attacker = seated(self.close.attacker, ATTACKER_ID)
        laid = lay_pairing(self.close, attacker, seated(self.close.target, TARGET_ID))
        self.menu = combat.menu_for(laid, attacker)
        paired = combat.paired_attack(self.close, self.menu)
        assert paired is not None
        self.paired = paired

    def priced(self, letter: str = "") -> tuple[str, str]:
        read = read_exchange(self.close, letter=letter)
        return read.priced_letter, read.priced_attack

    def test_unchosen_it_names_the_pairing_s_own_attack(self):
        self.assertEqual(self.priced(), (self.paired.letter, self.paired.name))

    def test_each_attack_chosen_is_the_one_named(self):
        chosen = [
            option
            for option in self.menu
            if option.target_id == TARGET_ID
            and combat.option_meant(self.close, self.menu, option.letter) is option
        ]
        # Something to prove: an attack the row does not price unchosen.
        self.assertTrue(
            [option for option in chosen if option.name != self.paired.name]
        )
        for option in chosen:
            with self.subTest(letter=option.letter):
                self.assertEqual(
                    self.priced(option.letter), (option.letter, option.name)
                )

    def test_the_last_shot_chosen_is_named_in_place_of_the_blow(self):
        self.assertNotEqual(self.priced(), ("l", ONE_LAST_SHOT))
        self.assertNotEqual(self.paired.name, ONE_LAST_SHOT)
        self.assertEqual(self.priced("l"), ("l", ONE_LAST_SHOT))


class ALastShotStatedTest(StatedTestCase):
    """An archer beside Kael, its last shot spent: a total stated for the
    Game Master's own dice is refused, and nothing is written."""

    def setUp(self):
        super().setUp()
        archer = self.a_person_rolled_here("archer")
        self.archer_name = archer.display_name
        self.at_kael = pair(self.expedition.pk, figure_ref(archer.pk), self.kael_ref)
        self.drawn_before = ready_on_the_workbench(
            self.expedition.pk, self.game_master, self.at_kael.pk
        )
        assert self.drawn_before.exchange is not None
        self.assertEqual(self.drawn_before.exchange.asked_mark, "1d20,attack")
        self.act(A_MISS, self.at_kael, letter="l")

    def test_the_page_drawn_now_shows_no_box_and_a_total_is_refused(self):
        self.assertIsNone(read_exchange(self.fresh(self.at_kael)).owed)
        # The next turn, its initiative the site's: still beside Kael, the
        # archer has no last shot back.
        self.never.stop()
        begin_next_turn(self.expedition.pk, self.game_master, 0)
        self.never.start()
        self.assertIsNone(read_exchange(self.fresh(self.at_kael)).owed)
        self.assert_nothing_to_choose(self.at_kael)

    def test_a_page_drawn_before_the_shot_has_moved_on(self):
        self.assert_drawn_before_refused(self.drawn_before)


class HeldWhileShootingScene:
    """An archer set to shoot the wolf four hexes off, while a second wolf
    is set hand to hand with the archer from its front."""

    def set_the_scene(self, archer: ExpeditionFigure) -> None:
        case: ShotsTestCase | StatedTestCase = self  # type: ignore[assignment]
        self.archer = archer
        self.archer_ref = figure_ref(archer.pk)
        expedition = case.expedition.pk
        self.at_the_wolf = pair(expedition, self.archer_ref, figure_ref(case.wolf.pk))
        set_facts(
            self.at_the_wolf.pk,
            arc="front",
            range_hexes="4",
            modifier=0,
        )
        self.loose_row_asked = read_exchange(case.fresh(self.at_the_wolf)).asked_mark
        (self.other_wolf,) = case.stand()
        self.at_its_throat = pair(
            expedition, figure_ref(self.other_wolf.pk), self.archer_ref
        )

    def attacks_at_the_target(self, pairing: Pairing) -> set[str]:
        """The engine's names for what the row offers at its own target."""
        case: ShotsTestCase = self  # type: ignore[assignment]
        pairing = case.fresh(pairing)
        attacker = seated(pairing.attacker, ATTACKER_ID)
        laid = lay_pairing(pairing, attacker, seated(pairing.target, TARGET_ID))
        return {
            option.name
            for option in combat.menu_for(laid, attacker)
            if option.target_id == TARGET_ID
        }

    def engine_on_the_whole_table(self, *, with_the_other_wolf: bool) -> set[str]:
        """What the engine offers the archer at the far wolf with all three
        stood on one table by hand: the archer at the centre, the far wolf
        four hexes off, the other wolf beside the archer facing it."""
        case: ShotsTestCase = self  # type: ignore[assignment]
        archer = seated(Seat.objects.get(figure=self.archer), 1)
        far = seated(Seat.objects.get(figure=case.wolf), 2)
        near = seated(
            Seat.objects.get_or_create(
                figure=self.other_wolf, defaults={"expedition": case.expedition}
            )[0],
            3,
        )
        archer.position, archer.facing, archer.team = (0, 0), 0, "archer"
        near.position = hexes.neighbors((0, 0))[0]
        near.facing = hexes.direction_towards(near.position, (0, 0))
        far.team = near.team = "wolves"
        far.position = next(
            cell for cell in hexes.ring(4) if hexes.distance(cell, near.position) > 4
        )
        far.facing = hexes.direction_towards(far.position, (0, 0))
        figures = [archer, far, *([near] if with_the_other_wolf else [])]
        state = BattleState(arena_radius=10, combatants=figures)
        return {
            option.name
            for option in player_menu(TARMAR_PROFILE, state, archer)
            if option.target_id == far.combatant_id
        }


class HeldWhileShootingTest(HeldWhileShootingScene, ShotsTestCase):
    def setUp(self):
        super().setUp()
        self.set_the_scene(self.a_person("archer"))

    def test_the_row_offers_what_the_engine_offers_on_the_whole_table(self):
        self.assertIn(
            MISSILE_ATTACK, self.engine_on_the_whole_table(with_the_other_wolf=False)
        )
        whole = self.engine_on_the_whole_table(with_the_other_wolf=True)
        self.assertNotIn(MISSILE_ATTACK, whole)
        self.assertEqual(self.attacks_at_the_target(self.at_the_wolf), whole)
        row = read_exchange(self.fresh(self.at_the_wolf))
        self.assertFalse(resolvable(row))
        self.assertIsNone(row.owed)
        # The archer's One Last Shot is at the wolf beside it, on that
        # pairing's own row, and not offered here.
        at_its_side = pair(
            self.expedition.pk,
            self.archer_ref,
            figure_ref(self.other_wolf.pk),
        )
        self.assertIn(ONE_LAST_SHOT, self.attacks_at_the_target(at_its_side))
        # Parted, the archer shoots freely again.
        combat.unpair(self.expedition.pk, self.game_master, self.at_its_throat.pk)
        combat.unpair(self.expedition.pk, self.game_master, at_its_side.pk)
        self.assertIn(MISSILE_ATTACK, self.attacks_at_the_target(self.at_the_wolf))

    def test_its_last_shot_spent_it_still_has_no_shot_at_the_far_wolf(self):
        at_its_side = pair(
            self.expedition.pk,
            self.archer_ref,
            figure_ref(self.other_wolf.pk),
        )
        self.act(A_MISS, at_its_side, letter="l")
        self.assertNotIn(ONE_LAST_SHOT, self.attacks_at_the_target(at_its_side))
        Seat.objects.filter(figure=self.archer).update(table_state={})
        whole_unspent = self.engine_on_the_whole_table(with_the_other_wolf=True)
        Seat.objects.filter(figure=self.archer).update(
            table_state={LAST_SHOT_SPENT: True}
        )
        self.assertEqual(self.attacks_at_the_target(self.at_the_wolf), whole_unspent)
        self.assertNotIn(MISSILE_ATTACK, whole_unspent)

    def test_resolving_it_here_is_refused_and_no_die_is_thrown(self):
        refused = words().refusals.no_attack_to_resolve.format(
            attacker=self.archer.display_name, target=self.wolf.display_name
        )
        with self.assertRaises(ExpeditionRefusal) as asked:
            self.act([*A_HIT, *DAMAGE], self.at_the_wolf)
        self.assertEqual(str(asked.exception), refused)
        with self.assertRaises(ExpeditionRefusal):
            self.act([*A_HIT, *DAMAGE], self.at_the_wolf, letter="f")
        self.assertEqual(self.dice.asked, [])


class HeldWhileShootingStatedTest(HeldWhileShootingScene, StatedTestCase):
    def setUp(self):
        super().setUp()
        self.set_the_scene(self.a_person_rolled_here("archer"))

    def test_a_total_stated_is_refused_and_nothing_written(self):
        self.assertEqual(self.asked(self.at_the_wolf), "")
        self.assert_nothing_to_choose(self.at_the_wolf)

    def test_a_page_drawn_before_the_wolf_closed_takes_nothing(self):
        """The page asked for the shot's d20 before the second wolf closed;
        the archer has no shot now, and the die is refused saying why."""
        self.assertEqual(self.loose_row_asked, "1d20,attack")
        read = ready_on_the_workbench(
            self.expedition.pk, self.game_master, self.at_the_wolf.pk
        )
        stood = self.what_stands()
        with self.assertRaises(ExpeditionRefusal) as refused:
            hold_total(
                self.expedition.pk,
                self.game_master,
                read.mark,
                15,
                0,
                self.loose_row_asked,
            )
        self.assertEqual(str(refused.exception), read.dice_why_not)
        self.assertEqual(self.what_stands(), stood)


class TwoToHoldTheLargeTest(HeldWhileShootingScene, ShotsTestCase):
    """A beast of three hexes takes two foes to engage (the engine's
    engagement table): every pairing it has hand to hand stands on its
    table, so two wolves at it, each in a pairing of its own, hold it where
    one does not."""

    def test_one_wolf_at_it_does_not_hold_it_and_two_do(self):
        (big,) = self.stand(slug="test-three-hex", name="Test Three Hex", size_hexes=3)
        charging = pair(self.expedition.pk, figure_ref(big.pk), self.kael_ref)
        charging = self.at_range(charging, 3)
        blows = set(combat.BLOWS)
        free = self.attacks_at_the_target(charging) & blows
        self.assertTrue(free, "the engine offers the beast a charge at Kael")
        for count in (1, 2):
            (wolf,) = self.stand()
            pair(
                self.expedition.pk,
                figure_ref(wolf.pk),
                figure_ref(big.pk),
            )
            with self.subTest(wolves=count):
                held = self.attacks_at_the_target(charging) & blows
                self.assertEqual(held, free if count == 1 else set())

    def test_foes_it_strikes_in_their_side_do_not_help_one_at_its_front_hold_it(
        self,
    ):
        """A foe it strikes in the side sees it in its side: its front hexes
        are kept off the beast's body, however large the beast."""
        (big,) = self.stand(slug="test-three-hex", name="Test Three Hex", size_hexes=3)
        big_ref = figure_ref(big.pk)
        charging = self.at_range(
            pair(self.expedition.pk, big_ref, self.kael_ref),
            3,
        )
        blows = set(combat.BLOWS)
        free = self.attacks_at_the_target(charging) & blows
        (holding, *struck) = self.stand(5)
        pair(self.expedition.pk, figure_ref(holding.pk), big_ref)
        for wolf in struck:
            striking = pair(self.expedition.pk, big_ref, figure_ref(wolf.pk))
            set_facts(
                striking.pk,
                arc=ARC_SIDE,
                range_hexes="",
                modifier=0,
            )
        self.assertTrue(free)
        self.assertEqual(self.attacks_at_the_target(charging) & blows, free)


class RingedTest(ShotsTestCase):
    def test_a_figure_ringed_already_takes_no_more_beside_it_and_raises_nothing(
        self,
    ):
        """Six one-hex foes fill every hex beside a one-hex figure; a
        seventh set against it hand to hand is not put on its table."""
        archer = self.a_person("archer")
        wolves = self.stand(7)
        for wolf in wolves:
            pair(
                self.expedition.pk,
                figure_ref(wolf.pk),
                figure_ref(archer.pk),
            )
        seat = Seat.objects.get(figure=archer)
        beside = combat.hand_to_hand_with(seat)
        self.assertEqual(len(beside), len(wolves))
        state = table.lay_alone(seated(seat, ATTACKER_ID), beside)
        self.assertEqual(len(state.combatants), 1 + len(hexes.neighbors((0, 0))))
        self.next_turn()

    def test_one_who_holds_it_is_never_crowded_off_by_those_it_strikes(self):
        """An archer strikes six wolves from behind, which fill every hex
        beside it; a seventh, set against it face-on in a later pairing,
        still stands beside it and holds it, and the row names the wolf left
        off."""
        archer = self.a_person("archer")
        archer_ref = figure_ref(archer.pk)
        shooting = self.at_range(
            pair(self.expedition.pk, archer_ref, self.kael_ref),
            6,
        )
        (*struck, holding) = self.stand(7)
        for wolf in struck:
            striking = pair(self.expedition.pk, archer_ref, figure_ref(wolf.pk))
            set_facts(
                striking.pk,
                arc=ARC_REAR,
                range_hexes="",
                modifier=0,
            )
        row = read_exchange(self.fresh(shooting))
        self.assertIn(MISSILE_ATTACK, self.offered(shooting))
        self.assertEqual(row.left_off_note, "")
        pair(self.expedition.pk, figure_ref(holding.pk), archer_ref)
        self.assertNotIn(MISSILE_ATTACK, self.offered(shooting))
        said = words().combat_panel
        self.assertEqual(
            read_exchange(self.fresh(shooting)).left_off_note,
            said.left_off_note.format(
                attacker=archer.display_name, names=struck[-1].display_name
            ),
        )


class APersonShootsTest(ShotsTestCase):
    def test_a_person_s_shot_is_resolved_as_a_shot(self):
        """A person's dice are the site's, and a person may shoot (the board
        seats no beast with a missile attack)."""
        archer = self.a_person("archer")
        shooting = self.at_range(
            pair(
                self.expedition.pk,
                figure_ref(archer.pk),
                self.kael_ref,
            ),
            6,
        )
        shot = self.act(A_MISS, shooting)
        self.assertEqual(shot.payload[PAYLOAD_OPTION], MISSILE_ATTACK)


def _standing(combatant_id: int, size_hexes: int) -> CombatantState:
    """A figure for a table of its own, of a size."""
    return CombatantState(
        combatant_id=combatant_id, name=f"figure {combatant_id}", size_hexes=size_hexes
    )


def _engaged(figure: CombatantState, state: BattleState) -> bool:
    """Whether the engine's engagement table holds the figure, by the front
    hexes of everyone else on its table (``hexes.figure_engaged``)."""
    return hexes.figure_engaged(
        figure.footprint,
        figure.size_hexes,
        [
            (other.front_hexes, other.size_hexes)
            for other in state.combatants
            if other is not figure
        ],
    )


class BesideStandsAsItsPairingSaysTest(SimpleTestCase):
    """Whoever stands beside a figure for a pairing of its own holds the
    figure in its front hexes exactly when that pairing has it see the
    figure in its front, whatever the size of either."""

    #: Each pairing's facts as a figure beside reads them: the arc it sees
    #: the figure in, and the arc of the figure it stands in.
    FACTS = (
        *((arc, ARC_FRONT) for arc in ARCS),
        (ARC_FRONT, ARC_SIDE),
        (ARC_FRONT, ARC_REAR),
    )
    SIZES = (1, 2, 3, 7)

    def test_each_holds_the_figure_exactly_when_its_pairing_says(self):
        for size, other_size in itertools.product(self.SIZES, repeat=2):
            for facts in itertools.product(self.FACTS, repeat=2):
                figure = _standing(1, size)
                beside = [
                    table.Beside(
                        _standing(3 + order, other_size if order else 1), sees, stands
                    )
                    for order, (sees, stands) in enumerate(facts)
                ]
                state = table.lay_alone(figure, beside)
                body = set(figure.footprint)
                for each in beside:
                    with self.subTest(size=size, other=other_size, facts=facts):
                        self.assertIn(each.figure, state.combatants)
                        self.assertEqual(
                            bool(each.figure.front_hexes & body),
                            each.sees_it_in == ARC_FRONT,
                        )
                        self.assertEqual(
                            hexes.arc_of(
                                each.figure.position,
                                each.figure.facing,
                                figure.position,
                            ),
                            each.sees_it_in,
                        )

    def test_the_largest_takes_three_at_its_front_and_one_struck_is_none(self):
        figure = _standing(1, max(self.SIZES))
        assert hexes.engagement_threshold(figure.size_hexes) == 3
        at_its_front = [
            table.Beside(_standing(3 + order, 1), ARC_FRONT, ARC_FRONT)
            for order in range(3)
        ]
        struck = table.Beside(_standing(9, 1), ARC_SIDE, ARC_FRONT)
        self.assertFalse(
            _engaged(figure, table.lay_alone(figure, [*at_its_front[:2], struck]))
        )
        self.assertTrue(_engaged(figure, table.lay_alone(figure, at_its_front)))

    def test_those_who_hold_it_are_placed_before_those_it_only_strikes(self):
        figure = _standing(1, 1)
        struck = [
            table.Beside(_standing(3 + order, 1), ARC_REAR, ARC_FRONT)
            for order in range(len(hexes.neighbors((0, 0))))
        ]
        holding = table.Beside(_standing(20, 1), ARC_FRONT, ARC_FRONT)
        laid = table.lay_out(
            figure,
            _standing(2, 1),
            arc=ARC_FRONT,
            distance=6,
            beside_attacker=[*struck, holding],
        )
        self.assertIn(holding.figure, laid.state.combatants)
        self.assertEqual(laid.left_off, (struck[-1].figure.name,))
        self.assertTrue(_engaged(figure, laid.state))
        alone = table.lay_alone(_standing(1, 1), [*struck, holding])
        self.assertIn(holding.figure, alone.combatants)


class OneDistanceForTwoFiguresTest(ShotsTestCase):
    """Two figures stand hand to hand or so many hexes apart, never both:
    the pairings of the same two either way round share one range. Kael is
    set against the wolf and the wolf against Kael."""

    def select(self, pairing: Pairing) -> workbench.WorkbenchReading:
        """Press a pairing's Select on the workbench."""
        self.expedition.refresh_from_db()
        mark = workbench.reading(self.expedition, self.game_master).mark
        return workbench.choose(
            self.expedition.pk, self.game_master, mark, {"pairing": str(pairing.pk)}
        )

    def set_wolf_s_facts(self, **facts: object) -> None:
        stated = {"arc": ARC_FRONT, "range_hexes": "", "modifier": 0, **facts}
        set_facts(self.wolf_at_kael.pk, **stated)

    def test_a_range_set_on_one_is_set_on_the_other_and_nothing_else_is(self):
        self.set_wolf_s_facts(arc=ARC_REAR, modifier=2)
        self.at_range(self.kael_at_wolf, 4)
        wolf_s = self.fresh(self.wolf_at_kael)
        self.assertEqual(
            (wolf_s.range_hexes, wolf_s.arc, wolf_s.modifier), (4, ARC_REAR, 2)
        )
        self.set_wolf_s_facts(arc=ARC_REAR, modifier=2, range_hexes="")
        self.assertIsNone(self.fresh(self.kael_at_wolf).range_hexes)

    def test_dice_held_the_other_way_round_refuse_a_range_and_name_that_row(self):
        Pairing.objects.filter(pk=self.wolf_at_kael.pk).update(stated=[10])
        read = self.select(self.kael_at_wolf)
        with self.assertRaises(ExpeditionRefusal) as refused:
            workbench.choose(
                self.expedition.pk, self.game_master, read.mark, {"range": "4"}
            )
        self.assertEqual(
            str(refused.exception),
            words().refusals.reverse_facts_locked.format(
                attacker=self.wolf.display_name, target="Kael"
            ),
        )
        self.assertIsNone(self.fresh(self.kael_at_wolf).range_hexes)
        self.assertIsNone(self.fresh(self.wolf_at_kael).range_hexes)
        # The rest of the pair's facts are its own, and move.
        read = workbench.choose(
            self.expedition.pk,
            self.game_master,
            read.mark,
            {"arc": ARC_SIDE, "range": "", "modifier": "1"},
        )
        self.assertEqual((read.arc, read.modifier), (ARC_SIDE, 1))

    def test_a_pairing_made_the_other_way_round_takes_the_range_there(self):
        combat.unpair(self.expedition.pk, self.game_master, self.wolf_at_kael.pk)
        self.at_range(self.kael_at_wolf, 5)
        back = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.assertEqual(back.range_hexes, 5)

    def test_an_archer_can_no_longer_be_at_a_wolf_s_throat_and_shoot_it(self):
        """Whichever is set first, the archer's shot at the wolf four hexes
        off and the wolf's pairing at the archer stand at one distance, so
        the archer's row and its turn read it the same way: free."""
        for wolf_first in (False, True):
            with self.subTest(wolf_first=wolf_first):
                archer = self.a_person("archer")
                archer_ref = figure_ref(archer.pk)
                (wolf,) = self.stand()
                wolf_ref = figure_ref(wolf.pk)
                if wolf_first:
                    back = pair(self.expedition.pk, wolf_ref, archer_ref)
                shooting = self.at_range(
                    pair(self.expedition.pk, archer_ref, wolf_ref),
                    4,
                )
                if not wolf_first:
                    back = pair(self.expedition.pk, wolf_ref, archer_ref)
                self.assertEqual(self.fresh(back).range_hexes, 4)
                seat = Seat.objects.get(figure=archer)
                self.assertEqual(combat.hand_to_hand_with(seat), [])
                self.assertIn(MISSILE_ATTACK, self.offered(shooting))
                row = read_exchange(self.fresh(shooting))
                self.assertEqual(row.distance_note, "")

    def test_facts_left_contradictory_are_said_and_the_next_change_evens_them(self):
        """A table set before the two rows were kept in step may hold the
        wolf three hexes off Kael and Kael hand to hand with it. Both rows
        say so, and the next facts stated on either set both."""
        Pairing.objects.filter(pk=self.wolf_at_kael.pk).update(range_hexes=3)
        said = words().combat_panel
        for pairing, attacker, target in (
            (self.kael_at_wolf, "Kael", self.wolf.display_name),
            (self.wolf_at_kael, self.wolf.display_name, "Kael"),
        ):
            with self.subTest(attacker=attacker):
                self.assertEqual(
                    read_exchange(self.fresh(pairing)).distance_note,
                    said.distance_note.format(attacker=attacker, target=target),
                )
        # The workbench says it of the pair chosen.
        self.select(self.kael_at_wolf)
        self.login_as(self.game_master)
        page = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(
            escape(
                said.distance_note.format(
                    attacker="Kael", target=self.wolf.display_name
                )
            ),
            page,
        )
        self.set_wolf_s_facts(range_hexes="3")
        self.assertEqual(self.fresh(self.kael_at_wolf).range_hexes, 3)
        for pairing in (self.kael_at_wolf, self.wolf_at_kael):
            self.assertEqual(read_exchange(self.fresh(pairing)).distance_note, "")


class HeldDiceAndTheirTableTest(StatedTestCase):
    """Dice stated at the table were thrown against the pairing's table as
    it stood at the first of them: whoever is on it and how each stands. A
    table changed since, by any path, leaves them stale: the row says so
    and offers only Start over, and a die stated for it is refused. An
    archer shoots the wolf four hexes off; another wolf is stood beside."""

    def setUp(self):
        super().setUp()
        self.archer = self.a_person_rolled_here("archer")
        self.archer_ref = figure_ref(self.archer.pk)
        self.shooting = pair(self.expedition.pk, self.archer_ref, self.wolf_ref)
        self.set(self.shooting, range_hexes="4")
        (self.other,) = self.stand()
        self.other_ref = figure_ref(self.other.pk)

    def set(self, pairing: Pairing, **facts: object) -> None:
        stated = {"arc": ARC_FRONT, "range_hexes": "", "modifier": 0, **facts}
        set_facts(pairing.pk, **stated)

    def stance(self, ref: str, stance: str, taken: bool) -> None:
        combat.set_stance(self.expedition.pk, self.game_master, ref, stance, taken)

    def hold(self, pairing: Pairing) -> str:
        """A hit stated for the row's attack, its damage owed; the box's
        mark as the page then shows it."""
        self.state(self.a_hit(pairing), pairing=pairing)
        assert self.held(pairing), "a hit asks for its damage"
        return self.asked(pairing)

    def assert_stale(self, pairing: Pairing, asked: str) -> None:
        """The row says the dice no longer fit and asks for none, a die
        stated for it from the page drawn before is refused in those words
        and nothing is written, and Start over lets them go."""
        row = read_exchange(self.fresh(pairing))
        self.assertEqual(row.stated_note, combat.stale_words())
        self.assertIsNone(row.owed)
        held, kinds = self.held(pairing), self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.state(3, pairing=pairing, asked=asked)
        self.assertEqual(str(refused.exception), combat.stale_words())
        self.assertEqual((self.held(pairing), self.kinds()), (held, kinds))
        combat.start_over(
            self.expedition.pk, self.game_master, pairing.pk, combat.stated_mark(held)
        )
        self.assertEqual(self.held(pairing), [])
        self.assertEqual(self.fresh(pairing).stated_against, "")
        self.assertEqual(read_exchange(self.fresh(pairing)).stated_note, "")

    def test_nothing_changed_the_dice_go_on_and_finish(self):
        asked = self.hold(self.shooting)
        row = read_exchange(self.fresh(self.shooting))
        self.assertEqual(row.stated_note, "")
        self.assertEqual(self.fresh(self.shooting).stated_against, row.table_mark)
        assert row.owed is not None
        self.assertNotIsInstance(
            self.state(row.owed.minimum, pairing=self.shooting, asked=asked), Owed
        )
        self.assertEqual(self.fresh(self.shooting).stated_against, "")

    def test_figures_renamed_while_dice_are_held_leave_them_to_finish(self):
        """A name is no roll's: the archer, its target and the wolf beside
        it renamed, the shot held goes on, and the player keeps the d20."""
        striking = pair(self.expedition.pk, self.archer_ref, self.other_ref)
        self.set(striking, arc=ARC_REAR)
        self.hold(self.shooting)
        for figure, name in (
            (self.archer, "Fletch"),
            (self.wolf, "Greyback"),
            (self.other, "Zed"),
        ):
            encounters.rename_figure(
                self.expedition.pk, self.game_master, figure.pk, name
            )
        row = read_exchange(self.fresh(self.shooting))
        self.assertEqual(row.stated_note, "")
        self.assertEqual(self.fresh(self.shooting).stated_against, row.table_mark)
        assert row.owed is not None
        self.assertNotIsInstance(
            self.state(row.owed.minimum, pairing=self.shooting), Owed
        )

    def test_a_foe_beside_it_getting_up_leaves_a_shot_held_stale(self):
        """Down, the wolf beside the archer engages nobody and the archer
        shoots; standing, it holds the archer, and the shot's damage would
        be thrown on a table the d20 was not."""
        pair(self.expedition.pk, self.other_ref, self.archer_ref)
        self.stance(self.other_ref, PRONE, True)
        self.assertIn(MISSILE_ATTACK, offered(self.shooting))
        asked = self.hold(self.shooting)
        self.stance(self.other_ref, PRONE, False)
        self.assertNotIn(MISSILE_ATTACK, offered(self.shooting))
        self.assert_stale(self.shooting, asked)

    def test_a_foe_beside_it_felled_on_another_row_leaves_it_stale(self):
        striking = pair(self.expedition.pk, self.archer_ref, self.other_ref)
        self.set(striking, arc=ARC_REAR)
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.other.pk, fatigue=1
        )
        asked = self.hold(self.shooting)
        felling = pair(self.expedition.pk, self.kael_ref, self.other_ref)
        self.never.stop()
        try:
            self.act([*A_HIT, *DAMAGE], felling)
        finally:
            self.never.start()
        fallen = seated(Seat.objects.get(figure=self.other), ATTACKER_ID)
        self.assertFalse(fallen.active)
        self.assert_stale(self.shooting, asked)

    def test_a_foe_beside_it_cleared_with_its_encounter_leaves_it_stale(self):
        striking = pair(self.expedition.pk, self.archer_ref, self.other_ref)
        self.set(striking, arc=ARC_REAR)
        asked = self.hold(self.shooting)
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, self.other.encounter_id
        )
        self.assert_stale(self.shooting, asked)

    def test_a_last_shot_held_goes_stale_when_the_foe_holding_it_goes_down(self):
        """Engaged by Kael beside it, the archer has its one last shot at
        him; Kael going down frees the archer, and the table is another."""
        at_kael = pair(self.expedition.pk, self.archer_ref, self.kael_ref)
        attacker = seated(at_kael.attacker, ATTACKER_ID)
        laid = lay_pairing(at_kael, attacker, seated(at_kael.target, TARGET_ID))
        attack = combat.paired_attack(at_kael, combat.menu_for(laid, attacker))
        self.assertEqual(getattr(attack, "name", None), ONE_LAST_SHOT)
        asked = self.hold(at_kael)
        self.stance(self.kael_ref, PRONE, True)
        self.assert_stale(at_kael, asked)

    def test_a_pairing_made_parted_or_changed_beside_it_leaves_it_stale(self):
        """Who stands beside Kael, and how, as his blow at the wolf is held:
        a wolf set at him, one parted from him, one stepping off or turning."""

        def beside_kael() -> Pairing:
            (wolf,) = self.stand()
            return pair(self.expedition.pk, figure_ref(wolf.pk), self.kael_ref)

        changes: dict[str, Callable[[Pairing], object]] = {
            "made": lambda _beside: beside_kael(),
            "parted": lambda beside: combat.unpair(
                self.expedition.pk, self.game_master, beside.pk
            ),
            "stepped off": lambda beside: self.set(beside, range_hexes="3"),
            "turned": lambda beside: self.set(beside, arc=ARC_REAR),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                beside = beside_kael()
                asked = self.hold(self.mine)
                change(beside)
                self.assert_stale(self.mine, asked)

    def test_its_own_modifier_on_another_row_leaves_it_as_it_was(self):
        (wolf,) = self.stand()
        beside = pair(self.expedition.pk, figure_ref(wolf.pk), self.kael_ref)
        asked = self.hold(self.mine)
        self.set(beside, modifier=2)
        self.assertEqual(read_exchange(self.fresh(self.mine)).stated_note, "")
        self.assertEqual(self.asked(), asked)

    def test_dice_held_from_before_the_table_was_kept_are_read_as_before(self):
        """Dice held with no table kept beside them go on as they did."""
        asked = self.hold(self.mine)
        Pairing.objects.filter(pk=self.mine.pk).update(stated_against="")
        (wolf,) = self.stand()
        pair(self.expedition.pk, figure_ref(wolf.pk), self.kael_ref)
        row = read_exchange(self.fresh(self.mine))
        self.assertEqual((row.stated_note, row.asked_mark), ("", asked))

    def test_a_row_whose_fighter_has_fallen_since_says_the_dice_are_stale(self):
        asked = self.hold(self.mine)
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=0
        )
        row = read_exchange(self.fresh(self.mine))
        self.assertTrue(row.why_not)
        self.assertEqual(row.stated_note, combat.stale_words())
        with self.assertRaises(ExpeditionRefusal):
            self.state(3, asked=asked)

    def test_the_page_shows_a_stale_row_its_dice_and_start_over_alone(self):
        pair(self.expedition.pk, self.other_ref, self.archer_ref)
        self.stance(self.other_ref, PRONE, True)
        self.hold(self.shooting)
        self.stance(self.other_ref, PRONE, False)
        # The turn's initiative in, so the page has no die of its own to throw.
        self.roll_initiative_as_shown(Named(*[(1,)] * 5))
        self.login_as(self.game_master)
        page = self.client.get(self.url("dashboard")).content.decode()
        # The workbench holding them says so, and offers Start over alone.
        bench = re.search(
            r'<section class="expedition-workbench".*?</section>', page, re.S
        )
        assert bench is not None
        self.assertIn(escape(combat.stale_words()), bench.group(0))
        self.assertIn(self.url("start_over", self.shooting.pk), bench.group(0))
        self.assertNotIn("data-roll", bench.group(0))
        self.assertNotIn('id="expedition-workbench-resolve"', bench.group(0))
