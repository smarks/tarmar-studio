"""The combat workbench (tarmar-studio #427, Spencer's sketch of 2026-12-24).

The workbench keeps what the Game Master has chosen for the next action and
reads both fighters through the combat panel's own path. These tests hold
the reading to that path and the engine, the choices to their order and
their guards, and hold that choosing writes nothing at the table.
"""

import re
from collections.abc import Mapping
from html import unescape
from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied
from django.utils.html import escape
from tarmar_engine.combat_math import action_order_key

from characters.models import Character
from common.rolling import Roller
from expeditions import (
    action_due,
    combat,
    free_options,
    initiative,
    undo,
    workbench,
)
from expeditions.combat import figure_ref, member_ref, read_exchange
from expeditions.models import Pairing, Seat, Workbench
from expeditions.seating import DEFENDING, DODGING, PRONE, seat_ref, seated
from expeditions.services import ExpeditionRefusal
from expeditions.wording import words

from .helpers import (
    action_form,
    pair,
    resolve_pairing,
    set_stance,
    waits_for_initiative,
    with_fixed_wording,
)
from .test_combat import TableTestCase
from .test_combat_views import CombatPanelTestCase
from .test_encounter_views import found
from .test_resolve import Named


class WorkbenchTestCase(TableTestCase):
    """Kael with a sword, Mira, and a wolf, and the Game Master's draft."""

    def setUp(self):
        super().setUp()
        self.kael_ref = member_ref(self.kael.pk)
        self.mira_ref = member_ref(self.mira.pk)
        self.wolf_ref = figure_ref(self.wolf.pk)

    def read(self) -> workbench.WorkbenchReading:
        self.expedition.refresh_from_db()
        return workbench.reading(self.expedition, self.game_master)

    def choose(self, **given: Any) -> workbench.WorkbenchReading:
        return workbench.choose(
            self.expedition.pk, self.game_master, self.read().mark, given
        )

    def draft(self) -> Workbench:
        return Workbench.objects.get(
            expedition=self.expedition, game_master=self.game_master
        )

    def kael_at_the_wolf(self) -> workbench.WorkbenchReading:
        self.choose(actor=self.kael_ref)
        return self.choose(actor=self.kael_ref, target=self.wolf_ref)

    def the_attack(self, read: workbench.WorkbenchReading) -> workbench.OptionChoice:
        """The option the panel's row would price: the paired attack."""
        exchange = read.exchange
        assert exchange is not None
        letter = self.the_priced(exchange).letter
        return next(option for option in read.options if option.letter == letter)


class ReadingWritesNothingTest(WorkbenchTestCase):
    def test_a_fighter_never_paired_reads_in_both_boxes_and_nothing_is_written(self):
        """Must-fix 1: seats never saved are read, never saved."""
        kinds = self.kinds()
        read = self.kael_at_the_wolf()
        self.assertFalse(Seat.objects.exists())
        self.assertFalse(Pairing.objects.exists())
        assert read.actor_box is not None and read.target_box is not None
        kael = seated(Seat(expedition=self.expedition, member=self.kael), 1)
        self.assertEqual(read.actor_box.strength, kael.strength)
        self.assertEqual(read.actor_box.adjusted_dexterity, kael.adjusted_dexterity)
        self.assertEqual(read.target_box.card.name, self.wolf.display_name)
        # The attack's numbers are the panel's own for the same two.
        attack = self.the_attack(read)
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=attack.letter)
        read = self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=attack.letter,
            response=workbench.RESPONSE_NONE,
        )
        row = read_exchange(
            Pairing(
                expedition=self.expedition,
                attacker=Seat(expedition=self.expedition, member=self.kael),
                target=Seat(expedition=self.expedition, figure=self.wolf),
            ),
            letter=attack.letter,
            response=workbench.RESPONSE_NONE,
        )
        assert read.exchange is not None
        self.assertEqual(read.exchange.line, row.line)
        self.assertTrue(read.exchange.line)
        self.assertFalse(Seat.objects.exists())
        self.assertFalse(Pairing.objects.exists())
        self.assertEqual(self.kinds(), kinds)

    def test_the_reverse_and_the_engaged_of_an_unsaved_seat_are_none(self):
        unsaved = Seat(expedition=self.expedition, member=self.kael)
        self.assertEqual(combat.in_melee_with(unsaved), [])
        self.assertIsNone(
            combat.reverse_of(
                Pairing(attacker=unsaved, target=self.seat(figure=self.wolf))
            )
        )


class ActorsTest(WorkbenchTestCase):
    def actions_order(self) -> list[str]:
        """Everyone at the table by the engine's Actions order key."""
        seats = combat.seats_at_the_table(self.expedition)
        figures = {
            seat_ref(seat): seated(seat, index + 1) for index, seat in enumerate(seats)
        }
        return sorted(figures, key=lambda ref: action_order_key(figures[ref]))

    def movement_order(self) -> list[str]:
        """The turn's initiative as kept: the order the log prints."""
        self.expedition.refresh_from_db()
        order = initiative.of_turn(self.expedition)
        assert order is not None
        return [entry[initiative.REF] for entry in order]

    def initiative_against_adj_dex(self) -> list[str]:
        """Roll initiative, then set the totals so the turn's movement order
        runs the Actions order backwards: the lowest adjDEX moves first."""
        Character.objects.filter(pk=self.mira.pk).update(dexterity=17)
        Character.objects.filter(pk=self.kael.pk).update(dexterity=14)
        self.roll_initiative_as_shown(Named((2,), (5,), (3,)))
        by_adj_dex = self.actions_order()
        for total, ref in enumerate(by_adj_dex, start=30):
            self.set_initiative_as_shown(ref, total)
        moving = self.movement_order()
        self.assertEqual(moving, by_adj_dex[::-1])
        return moving

    def test_before_initiative_the_actors_run_in_the_actions_order(self):
        Character.objects.filter(pk=self.mira.pk).update(dexterity=17)
        refs = [choice.ref for choice in self.read().actors]
        self.assertEqual(refs, self.actions_order())
        self.assertEqual(refs[0], self.mira_ref)
        for choice in self.read().actors:
            with self.subTest(fighter=choice.ref):
                self.assertIn(words().workbench.initiative_not_rolled, choice.words)

    def test_once_rolled_the_actors_run_in_the_movement_order(self):
        """Issue #517: Select actor follows the rolled initiative, the order
        the engine kept, not adjDEX, each fighter's total beside them."""
        moving = self.initiative_against_adj_dex()
        read = self.read()
        self.assertEqual([choice.ref for choice in read.actors], moving)
        self.assertNotEqual(moving, self.actions_order())
        totals = initiative.reading(
            self.expedition, combat.seats_at_the_table(self.expedition)
        )
        for choice in read.actors:
            with self.subTest(fighter=choice.ref):
                self.assertIn(
                    words().workbench.initiative.format(
                        total=totals.total_of(choice.ref)
                    ),
                    choice.words,
                )

    def test_a_tie_in_initiative_falls_as_the_movement_order_breaks_it(self):
        """Kael and Mira tie on their totals; the engine breaks it (the
        higher adjDEX), and Select actor keeps the engine's order."""
        self.initiative_against_adj_dex()
        self.set_initiative_as_shown(self.kael_ref, 40)
        self.set_initiative_as_shown(self.mira_ref, 40)
        refs = [choice.ref for choice in self.read().actors]
        moving = self.movement_order()
        self.assertEqual(refs, moving)
        self.assertEqual(moving[:2], [self.mira_ref, self.kael_ref])

    def test_one_who_has_not_rolled_follows_those_who_have(self):
        moving = self.initiative_against_adj_dex()
        (newcomer,) = self.stand()
        refs = [choice.ref for choice in self.read().actors]
        self.assertEqual(refs, [*moving, figure_ref(newcomer.pk)])
        # Once they roll, the engine places them, and Select actor with it.
        self.roll_initiative_as_shown(Named((4,)))
        self.assertEqual(
            [choice.ref for choice in self.read().actors], self.movement_order()
        )

    def test_who_cannot_act_is_not_listed_and_cannot_be_chosen(self):
        Character.objects.filter(pk=self.mira.pk).update(
            is_alive=False, death_cause="a fall"
        )
        mira = next(
            choice for choice in self.read().actors if choice.ref == self.mira_ref
        )
        self.assertEqual(mira.why_not, words().combat_panel.is_dead.format(name="Mira"))
        self.assertNotIn(mira, self.read().shown_actors)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.choose(actor=self.mira_ref)
        self.assertEqual(str(refused.exception), mira.why_not)
        self.assertFalse(Workbench.objects.exists())

    def next_actor(self) -> workbench.WorkbenchReading:
        return workbench.next_actor(
            self.expedition.pk, self.game_master, self.read().mark
        )

    def test_next_actor_moves_down_the_order_past_who_cannot_act(self):
        """Down the order, past the wolf, felled; from the last, round to
        the top of the order (issue #520), nobody having acted."""
        Character.objects.filter(pk=self.kael.pk).update(dexterity=17)
        Character.objects.filter(pk=self.mira.pk).update(dexterity=14)
        order = [choice.ref for choice in self.read().actors]
        self.assertEqual(order[0], self.kael_ref)
        read = self.next_actor()
        self.assertEqual(read.actor, order[0])
        self.choose(actor=order[0])
        self.choose(actor=order[0], target=self.wolf_ref)
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        after = [ref for ref in order[1:] if ref != self.wolf_ref]
        read = self.next_actor()
        self.assertEqual((read.actor, read.target, read.letter), (after[0], "", ""))
        walked = [read.actor]
        for _ in after[1:]:
            walked.append(self.next_actor().actor)
        self.assertEqual(walked, after)
        self.assertEqual(self.read().next_actor, order[0])

    def test_with_everyone_else_unable_to_act_next_actor_is_off(self):
        Character.objects.filter(pk=self.mira.pk).update(
            is_alive=False, death_cause="a fall"
        )
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        read = self.choose(actor=self.kael_ref)
        self.assertEqual(read.next_actor, "")
        self.assertEqual(read.next_actor_why_not, words().workbench.next_actor_none)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.next_actor()
        self.assertEqual(str(refused.exception), words().workbench.next_actor_none)

    def test_next_actor_walks_the_movement_order(self):
        """Issue #517: Next actor steps through the rolled initiative, the
        same order Select actor lists, not adjDEX; from the last it goes
        round to the first (issue #520)."""
        moving = self.initiative_against_adj_dex()
        # The first is chosen already (issue #579).
        walked = [self.read().actor]
        for _ in moving[1:]:
            walked.append(self.next_actor().actor)
        self.assertEqual(walked, moving)
        self.assertEqual(self.read().next_actor, moving[0])

    def test_next_actor_counts_from_a_chosen_actor_since_felled(self):
        """The draft names an actor who has since fallen: they read as not
        chosen, but Next actor goes to the fighter after them in the order,
        not back to the top (issue #520, so that a Resolve that leaves its
        own actor down moves on past them)."""
        self.roll_initiative_as_shown(Named((2,), (5,), (3,)))
        for ref, total in (
            (self.kael_ref, 50),
            (self.wolf_ref, 40),
            (self.mira_ref, 30),
        ):
            self.set_initiative_as_shown(ref, total)
        self.assertEqual(
            self.movement_order(), [self.kael_ref, self.wolf_ref, self.mira_ref]
        )
        self.choose(actor=self.wolf_ref)
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        read = self.read()
        self.assertEqual(read.actor, "")
        self.assertEqual(read.next_actor, self.mira_ref)


class ChoicesTest(WorkbenchTestCase):
    def test_each_choice_waits_on_the_one_before_and_says_so(self):
        said = words().workbench
        # The rolls for initiative come first (issue #579); then nobody, by
        # the Game Master's own choice.
        self.assertEqual(self.read().target_why_not, waits_for_initiative())
        read = self.choose(actor="")
        self.assertEqual(read.target_why_not, said.choose_actor_first)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.choose(target=self.wolf_ref)
        self.assertEqual(str(refused.exception), said.choose_actor_first)
        read = self.choose(actor=self.kael_ref)
        self.assertEqual(read.options_why_not, said.choose_target_first)
        self.assertEqual(read.targets[-1].ref, workbench.NOBODY)
        self.assertNotIn(self.kael_ref, [choice.ref for choice in read.targets])
        read = self.choose(actor=self.kael_ref, target=self.wolf_ref)
        self.assertEqual(read.responses_why_not, said.choose_option_first)
        self.assertTrue(read.options)

    def test_a_new_actor_lets_go_of_all_after_it_and_a_new_target_of_the_option(self):
        read = self.kael_at_the_wolf()
        attack = self.the_attack(read)
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=attack.letter)
        self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=attack.letter,
            response=workbench.RESPONSE_NONE,
            modifier="2",
        )
        draft = self.draft()
        self.assertEqual(
            (draft.letter, draft.response, draft.modifier),
            (attack.letter, workbench.RESPONSE_NONE, 2),
        )
        # A new target, sent with the old option: the option goes.
        read = self.choose(
            actor=self.kael_ref, target=self.mira_ref, letter=attack.letter
        )
        draft = self.draft()
        self.assertEqual(
            (draft.target, draft.letter, draft.response, draft.modifier),
            (self.mira_ref, "", "", 0),
        )
        # A new actor: everything after it goes.
        self.choose(actor=self.mira_ref, target=self.mira_ref)
        draft = self.draft()
        self.assertEqual((draft.actor, draft.target), (self.mira_ref, ""))

    def test_a_pair_already_on_the_table_brings_its_facts(self):
        pairing = Pairing.objects.create(
            expedition=self.expedition,
            attacker=self.seat(member=self.kael),
            target=self.seat(figure=self.wolf),
            arc="rear",
            range_hexes=3,
            modifier=-2,
        )
        self.kael_at_the_wolf()
        draft = self.draft()
        self.assertEqual(
            (draft.arc, draft.range_hexes, draft.modifier), ("rear", 3, -2)
        )
        # The other way round takes the range alone, as a pairing made does.
        self.choose(actor=self.wolf_ref)
        self.choose(actor=self.wolf_ref, target=self.kael_ref)
        draft = self.draft()
        self.assertEqual(
            (draft.arc, draft.range_hexes, draft.modifier),
            ("front", pairing.range_hexes, 0),
        )

    def test_what_the_workbench_does_not_offer_is_refused(self):
        refusals = words().refusals
        read = self.kael_at_the_wolf()
        for given, refusal in (
            ({"actor": "member-0"}, refusals.unknown_fighter),
            ({"target": self.kael_ref}, refusals.paired_with_themself),
            ({"letter": "zz"}, refusals.workbench_option_not_offered),
            ({"arc": "above"}, refusals.unknown_arc),
        ):
            with (
                self.subTest(given=given),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.choose(
                    **{"actor": self.kael_ref, "target": self.wolf_ref, **given}
                )
            self.assertEqual(str(refused.exception), refusal)
        at_the_table = next(
            option
            for option in read.options
            if option.why_not == words().workbench.played_at_the_table
        )
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.choose(
                actor=self.kael_ref, target=self.wolf_ref, letter=at_the_table.letter
            )
        self.assertEqual(str(refused.exception), words().workbench.played_at_the_table)
        # A response before an option aimed at the target.
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.choose(actor=self.kael_ref, target=self.wolf_ref, response=DEFENDING)
        self.assertEqual(str(refused.exception), words().workbench.choose_option_first)
        draft = self.draft()
        self.assertEqual((draft.letter, draft.response), ("", ""))

    def test_a_choice_from_a_page_another_tab_moved_on_is_refused(self):
        self.choose(actor=self.kael_ref)
        old = self.read().mark
        self.choose(actor=self.mira_ref)
        for stale, refusal in (
            (old, words().refusals.workbench_moved_on),
            (None, words().refusals.nothing_seen),
        ):
            with (
                self.subTest(seen=stale),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                workbench.choose(
                    self.expedition.pk,
                    self.game_master,
                    stale,
                    {"actor": self.kael_ref},
                )
            self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.draft().actor, self.mira_ref)

    def test_players_choose_nothing(self):
        with self.assertRaises(PermissionDenied):
            workbench.choose(
                self.expedition.pk, self.player, "", {"actor": self.kael_ref}
            )
        with self.assertRaises(PermissionDenied):
            workbench.next_actor(self.expedition.pk, self.player, "")

    def test_each_game_master_has_a_draft_of_their_own(self):
        self.choose(actor=self.kael_ref)
        other = self.create_dm(username="second-game-master")
        self.assertEqual(workbench.reading(self.expedition, other).actor, "")

    def test_a_fighter_who_left_reads_as_not_chosen(self):
        self.kael_at_the_wolf()
        self.wolf.is_dead = True
        self.wolf.save(update_fields=["is_dead"])
        read = self.read()
        self.assertEqual(
            (read.actor, read.target, read.options), (self.kael_ref, "", ())
        )


class ResponsesTest(WorkbenchTestCase):
    def chose_the_attack(self) -> workbench.WorkbenchReading:
        read = self.kael_at_the_wolf()
        attack = self.the_attack(read)
        return self.choose(
            actor=self.kael_ref, target=self.wolf_ref, letter=attack.letter
        )

    def test_each_response_shows_what_the_attack_needs_with_it(self):
        read = self.chose_the_attack()
        self.assertTrue(read.priced)
        self.assertEqual(
            [response.value for response in read.responses], list(workbench.RESPONSES)
        )
        pairing = Pairing(
            expedition=self.expedition,
            attacker=Seat(expedition=self.expedition, member=self.kael),
            target=Seat(expedition=self.expedition, figure=self.wolf),
        )
        for response in read.responses:
            if response.why_not:
                continue
            with self.subTest(response=response.value):
                row = read_exchange(
                    pairing, letter=read.letter, response=response.value
                )
                assert row.target_number is not None and row.bonus is not None
                self.assertEqual(
                    response.needs,
                    combat.response_needs_words(row.target_number, row.bonus),
                )
        # Nothing chosen yet: a target with no stance has none to begin with.
        self.assertEqual(read.response, "")

    def test_a_stance_the_target_holds_is_chosen_to_begin_with(self):
        self.seat(figure=self.wolf, defending=True)
        read = self.chose_the_attack()
        self.assertEqual(read.response, DEFENDING)

    def test_a_response_chosen_moves_the_line(self):
        read = self.chose_the_attack()
        offered = [one.value for one in read.responses if not one.why_not]
        self.assertIn(DEFENDING, offered)
        read = self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=read.letter,
            response=DEFENDING,
        )
        self.assertEqual(read.response, DEFENDING)
        defend = next(one for one in read.responses if one.value == DEFENDING)
        assert read.exchange is not None
        said = words().combat_panel
        face = read.exchange.face
        self.assertEqual(defend.needs, said.response_needs.format(face=face))
        self.assertIn(said.needs.format(face=face), read.exchange.line)
        # A new option lets the response go, whatever the form still holds.
        # Kael has one option aimed at the wolf, so the draft is left
        # holding another, as a page drawn before would have it.
        attack = read.letter
        Workbench.objects.filter(pk=self.draft().pk).update(letter="k")
        read = self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=attack,
            response=DEFENDING,
        )
        self.assertEqual(self.draft().response, "")

    def test_a_response_the_target_cannot_take_is_refused_with_why(self):
        read = self.chose_the_attack()
        # The engine offers a wolf in melee no Dodge.
        dodge = next(one for one in read.responses if one.value == DODGING)
        self.assertEqual(
            dodge.why_not,
            words().workbench.response_not_offered.format(
                name=self.wolf.display_name, response=words().workbench.response_dodging
            ),
        )
        for response in read.responses:
            if not response.why_not:
                continue
            with (
                self.subTest(response=response.value),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.choose(
                    actor=self.kael_ref,
                    target=self.wolf_ref,
                    letter=read.letter,
                    response=response.value,
                )
            self.assertEqual(str(refused.exception), response.why_not)

    def test_an_option_aimed_at_nobody_is_chosen_with_a_fighter_the_target(self):
        """Issue #524: with a fighter the target, an option aimed at nobody
        that the dashboard takes (Defend, Sheathe) is the actor's own
        action, read off the pair's table: it can be chosen, asks for no
        response and throws no die, and Accept takes it at once. One played
        at the table says so and is refused."""
        said = words().workbench
        read = self.kael_at_the_wolf()
        alone = [option for option in read.options if not option.aimed]
        self.assertTrue(alone)
        self.assertIn("k", [option.letter for option in alone])
        for option in alone:
            with self.subTest(letter=option.letter):
                if option.why_not:
                    self.assertEqual(option.why_not, said.played_at_the_table)
                    with self.assertRaises(ExpeditionRefusal) as refused:
                        self.choose(
                            actor=self.kael_ref,
                            target=self.wolf_ref,
                            letter=option.letter,
                        )
                    self.assertEqual(str(refused.exception), option.why_not)
                    continue
                read = self.choose(
                    actor=self.kael_ref, target=self.wolf_ref, letter=option.letter
                )
                self.assertEqual(read.letter, option.letter)
                self.assertFalse(read.priced)
                self.assertEqual(read.responses, ())
                self.assertEqual(read.responses_why_not, said.responses_nobody)
                self.assertEqual(workbench.action_why_not(read), "")
                thrown = action_due.reading(self.expedition, read)
                assert thrown is not None
                self.assertEqual(thrown.rows, ())
        defend = next(option for option in alone if option.letter == "k")
        # With Nobody the target it is chosen too, and has no response: on
        # Kael's own table, with the wolf he is set in melee with beside
        # him, as the engine offers a Defend only to one engaged.
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        read = self.choose(
            actor=self.kael_ref, target=workbench.NOBODY, letter=defend.letter
        )
        self.assertEqual(read.letter, defend.letter)
        self.assertEqual(read.responses, ())
        self.assertEqual(read.responses_why_not, said.responses_nobody)

    def test_nobody_as_target_offers_the_options_aimed_at_nobody(self):
        self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        self.assertTrue(read.options)
        self.assertFalse(any(option.aimed for option in read.options))
        self.assertIsNone(read.target_box)
        self.assertFalse(read.facts_shown)
        # Until one is chosen, the responses say to choose one, as the dice do.
        first = words().workbench.choose_option_first
        self.assertEqual(
            (read.responses_why_not, workbench.action_why_not(read)), (first, first)
        )

    def test_what_a_response_costs_the_target_is_said_beside_the_responses(self):
        said = words().workbench
        Character.objects.filter(pk=self.kael.pk).update(dexterity=18)
        read = self.chose_the_attack()
        self.assertEqual(
            read.order_note,
            said.response_spends_action.format(
                name=self.wolf.display_name, responses=said.response_defending
            ),
        )
        # Once the wolf has struck this turn, that is what is said.
        resolve_pairing(
            self.expedition.pk,
            self.game_master,
            pair(self.expedition.pk, self.wolf_ref, self.kael_ref).pk,
            roller=Roller(),
        )
        read = self.read()
        self.assertEqual(
            read.order_note, said.target_has_acted.format(name=self.wolf.display_name)
        )

    def test_defend_taken_by_hand_this_turn_is_the_target_s_action(self):
        said = words().workbench
        Character.objects.filter(pk=self.kael.pk).update(dexterity=18)
        self.chose_the_attack()
        defended = set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        self.assertEqual(
            self.read().order_note,
            said.target_has_acted.format(name=self.wolf.display_name),
        )
        # Let go of, it was taken all the same: the action stands.
        let_go = set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, False
        )
        self.assertEqual(
            self.read().order_note,
            said.target_has_acted.format(name=self.wolf.display_name),
        )
        # The line that took it is the one Undo gives it back by.
        assert defended is not None and let_go is not None
        self.assertEqual(self.shown_undo(), let_go.sequence)
        undo.undo(self.expedition.pk, self.game_master, let_go.sequence)
        self.assertEqual(self.shown_undo(), defended.sequence)
        self.next_turn()
        # The new turn's initiative orders the workbench (issue #517): pin
        # Kael ahead of the wolf, whatever the dice gave.
        self.roll_initiative_as_shown()
        self.set_initiative_as_shown(self.kael_ref, 50)
        # Next turn let the choices go (issue #545).
        self.chose_the_attack()
        self.assertEqual(
            self.read().order_note,
            said.response_spends_action.format(
                name=self.wolf.display_name, responses=said.response_defending
            ),
        )


class OnlyWhatCanBeChosenTest(WorkbenchTestCase):
    """Issue #518: the page lists only what can be chosen, and the attack
    reads as an attack; the services still refuse the rest with why."""

    def the_listed_attack(
        self, read: workbench.WorkbenchReading
    ) -> workbench.OptionChoice:
        """The one option listed as the attack the exchange prices."""
        exchange = read.exchange
        assert exchange is not None and exchange.line
        (attack,) = [option for option in read.shown_options if option.attack]
        self.assertEqual(attack.letter, exchange.priced_letter)
        return attack

    @with_fixed_wording
    def test_the_attack_has_a_short_name_and_plain_details(self):
        """Issue #595: what it is made with, what it needs and what a hit
        does."""
        said = words().combat_panel
        read = self.kael_at_the_wolf()
        attack = self.the_listed_attack(read)
        assert read.exchange is not None and read.exchange.blow is not None
        face, damage, _stops = read.exchange.blow
        self.assertEqual(attack.name, said.attack_name.format(weapon="Broadsword"))
        self.assertEqual(
            attack.details,
            said.attack_details.format(
                needs=said.needs.format(face=face),
                damage=said.damage.format(dice=damage),
            ),
        )

    @with_fixed_wording
    def test_an_attack_from_the_rear_says_so_in_its_name(self):
        """The engine's own name for it is CHARGE ATTACK."""
        self.kael_at_the_wolf()
        read = self.choose(actor=self.kael_ref, target=self.wolf_ref, arc="rear")
        self.assertEqual(
            self.the_listed_attack(read).name,
            words().combat_panel.attack_name_how.format(
                weapon="Broadsword", how=words().combat_panel.from_rear
            ),
        )

    def test_the_details_are_the_same_whether_or_not_it_is_chosen(self):
        attack = self.the_listed_attack(self.kael_at_the_wolf())
        read = self.choose(
            actor=self.kael_ref, target=self.wolf_ref, letter=attack.letter
        )
        chosen = self.the_listed_attack(read)
        self.assertTrue(chosen.chosen)
        self.assertEqual((chosen.name, chosen.details), (attack.name, attack.details))

    def test_with_a_fighter_the_target_what_the_dashboard_takes_is_listed(self):
        """The attack, and the actor's own options the dashboard takes
        (issue #524), are listed; those played at the table are not."""
        read = self.kael_at_the_wolf()
        self.assertTrue(read.shown_options)
        self.assertTrue(any(option.aimed for option in read.shown_options))
        self.assertTrue(any(not option.aimed for option in read.shown_options))
        self.assertTrue(all(not option.why_not for option in read.shown_options))
        self.assertEqual(
            {option.why_not for option in read.options} - {""},
            {words().workbench.played_at_the_table},
        )
        self.assertEqual(read.options_note, "")

    def test_with_nobody_the_target_its_options_are_listed(self):
        self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        self.assertTrue(read.shown_options)
        self.assertFalse(any(option.aimed for option in read.shown_options))
        self.assertEqual(
            (*read.shown_options, *read.shown_calls),
            tuple(option for option in read.options if not option.why_not),
        )

    def test_with_nothing_the_workbench_can_take_one_line_says_so(self):
        """A blow from three hexes is a charge, moved at the table; with
        nothing else the dashboard resolves (forced here: the engine always
        offers a Dodge from a range, which the dashboard takes), nothing is
        left to list."""
        self.kael_at_the_wolf()
        with mock.patch.object(combat, "ON_THE_DASHBOARD", frozenset()):
            read = self.choose(actor=self.kael_ref, target=self.wolf_ref, range="3")
        self.assertTrue(read.options)
        self.assertEqual(read.shown_options, ())
        self.assertEqual(read.options_note, words().workbench.options_none)

    def test_the_line_in_place_of_the_options_fits_why_none_is_left(self):
        """Issue #518 review: with Nobody the target the advice is to choose
        a target; else to play it at the table or choose another target.
        (The advice to choose Nobody went with issue #524: an option aimed at
        nobody is chosen with a fighter the target too.)"""
        said = words().workbench

        def option(why_not: str) -> workbench.OptionChoice:
            return workbench.OptionChoice(
                letter="a",
                identity="",
                name="",
                details="",
                cost="",
                aimed=False,
                why_not=why_not,
            )

        cases = {
            "nobody the target": (
                workbench.NOBODY,
                (option(said.played_at_the_table),),
                said.options_none_alone,
            ),
            "a fighter the target": (
                self.wolf_ref,
                (option(said.played_at_the_table), option(said.played_at_the_table)),
                said.options_none,
            ),
        }
        for case, (target, options, line) in cases.items():
            with self.subTest(case=case):
                choice = workbench.Choice(ref=target, words="", chosen=True)
                read = workbench.WorkbenchReading(
                    mark="", targets=(choice,), options=options
                )
                self.assertEqual(read.target, target)
                self.assertEqual(read.options_note, line)

    def test_a_response_the_target_cannot_take_is_not_listed(self):
        read = self.kael_at_the_wolf()
        letter = self.the_attack(read).letter
        read = self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter)
        listed = [response.value for response in read.shown_responses]
        self.assertIn(workbench.RESPONSE_NONE, listed)
        # The engine offers a wolf in melee no Dodge.
        self.assertNotIn(DODGING, listed)
        self.assertIn(DODGING, [response.value for response in read.responses])

    def test_a_fallen_fighter_is_not_listed_as_a_target(self):
        self.choose(actor=self.kael_ref)
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        read = self.read()
        self.assertNotIn(self.wolf_ref, [choice.ref for choice in read.shown_targets])
        wolf = next(choice for choice in read.targets if choice.ref == self.wolf_ref)
        self.assertTrue(wolf.why_not)
        self.assertIn(workbench.NOBODY, [choice.ref for choice in read.shown_targets])
        # Nor as an actor (#582): the turn's order says why.
        self.assertNotIn(self.wolf_ref, [choice.ref for choice in read.shown_actors])
        row = next(row for row in read.order if row.ref == self.wolf_ref)
        self.assertTrue(row.cannot)


class NobodyToAttackTest(WorkbenchTestCase):
    """No other fighter can be attacked, and the actor can still act."""

    def setUp(self):
        super().setUp()
        self.party.memberships.filter(character=self.mira).delete()
        said = words().workbench
        self.instead = said.nobody_to_attack.format(end_turn=said.end_turn_button)

    def the_wolf_falls(self) -> str:
        """Fell the wolf; why it cannot be a target."""
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        return words().combat_panel.target_is_down.format(name=self.wolf.display_name)

    def assert_says(self, read: workbench.WorkbenchReading, line: str) -> None:
        self.assertEqual(
            {
                read.options_note,
                read.responses_why_not,
                workbench.action_why_not(read),
            },
            {line},
        )

    def assert_only_nobody(self, line: str) -> None:
        read = self.read()
        self.assertEqual(
            [choice.ref for choice in read.shown_targets], [workbench.NOBODY]
        )
        self.assert_says(read, line)
        self.assertFalse(read.awaits_a_choice)
        self.assertTrue(read.standing.to_act)

    def test_the_target_falls_while_chosen(self):
        read = self.kael_at_the_wolf()
        attack = self.the_attack(read)
        down = self.the_wolf_falls()
        line = words().workbench.target_unchosen_last.format(
            reason=down, instead=self.instead
        )
        for letter in ("", attack.letter):
            with self.subTest(letter=letter):
                Workbench.objects.update(letter=letter)
                self.assertEqual(
                    (self.draft().target, self.draft().letter), (self.wolf_ref, letter)
                )
                self.assert_only_nobody(line)

    def test_no_target_was_chosen(self):
        self.the_wolf_falls()
        self.choose(actor=self.kael_ref)
        self.assert_only_nobody(self.instead)
        # And Nobody offers an option to choose, standing or down.
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        self.assertTrue(read.shown_options)
        seat = self.seat(member=self.kael)
        Seat.objects.filter(pk=seat.pk).update(table_state={PRONE: True})
        self.assertTrue(self.read().shown_options)

    def test_there_was_never_an_enemy(self):
        self.expedition.figures.all().delete()
        self.choose(actor=self.kael_ref)
        self.assert_only_nobody(self.instead)

    def test_no_dice_wait_before_the_actor_is_chosen_either(self):
        self.assertTrue(self.choose(actor="").awaits_a_choice)
        self.the_wolf_falls()
        self.assertFalse(self.read().awaits_a_choice)

    def test_with_another_there_it_is_another_target(self):
        self.stand()
        read = self.kael_at_the_wolf()
        attack = self.the_attack(read)
        down = self.the_wolf_falls()
        line = words().workbench.target_unchosen.format(reason=down)
        for letter in ("", attack.letter):
            with self.subTest(letter=letter):
                Workbench.objects.update(letter=letter)
                self.assert_says(self.read(), line)
                self.assertTrue(self.read().awaits_a_choice)


class TurnAndFightTest(WorkbenchTestCase):
    def test_next_turn_lets_the_choices_go_and_end_combat_the_draft(self):
        read = self.kael_at_the_wolf()
        attack = self.the_attack(read)
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=attack.letter)
        self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=attack.letter,
            response=workbench.RESPONSE_NONE,
        )
        self.next_turn()
        draft = self.draft()
        # Who it goes to is test_workbench_next_turn's (issue #545).
        self.assertEqual((draft.target, draft.letter, draft.response), ("", "", ""))
        combat.end_combat(self.expedition.pk, self.game_master)
        self.assertFalse(Workbench.objects.exists())


class WorkbenchPanelTestCase(CombatPanelTestCase):
    """The workbench as the dashboard draws it, and posts from its forms."""

    def post(self, name: str, fields: Mapping[str, object]):
        return self.post_json(self.url(name), fields)

    def assert_the_action_waits(self, bench: str, why: str) -> None:
        """The Action Resolution panel keeps its place, gray: the attack's
        row and the damage's, every control off, over them what is still to
        be chosen, and Accept described by it (issues #581 and #594)."""
        self.assertEqual(self.why_no_accept(bench), why)
        self.assertIn(" data-action-waiting>", bench)
        form = action_form(bench)
        self.assertEqual(
            re.findall(r'data-action-row="([^"]*)"', form), ["attack", "damage"]
        )
        controls = re.findall(
            r'<(?:button type="submit"|input type="number")[^>]*>', form
        )
        # Roll and a number in each row, the points lost, Reroll and Accept.
        self.assertEqual(len(controls), 8)
        for control in controls:
            with self.subTest(control=control):
                self.assertRegex(control, r" disabled>$")
        accept = found(r'<button[^>]*id="expedition-action-accept"[^>]*>', form)
        self.assertIn('aria-describedby="expedition-action-why-not ', accept)
        self.assertEqual(
            re.findall(r'name="(?:total:[^"]*|fatigue|body)" value="([^"]*)"', form),
            [""] * 4,
        )

    def why_no_accept(self, bench: str) -> str:
        """What the page says to do in place of accepting the action: what
        is still to be chosen, said by the panel that waits; that the actor
        has acted; or, with its dice thrown, ``""``."""
        if 'id="expedition-workbench-acted"' in bench:
            self.assertNotIn('id="expedition-action', bench)
            said_by = "expedition-workbench-acted"
        elif 'id="expedition-action-why-not"' in bench:
            said_by = "expedition-action-why-not"
        else:
            self.assertIn('id="expedition-action-accept"', bench)
            return ""
        return unescape(found(rf'(?<=id="{said_by}")[^>]*>[^<]*', bench).split(">")[1])


class WorkbenchPanelTest(WorkbenchPanelTestCase):
    def test_with_nobody_to_attack_no_dice_wait_and_the_turn_can_be_ended(self):
        self.party.memberships.filter(character=self.mira).delete()
        self.post(
            "workbench_choose", {**self.form(self.bench()), "actor": self.kael_ref}
        )
        self.post(
            "workbench_choose", {**self.form(self.bench()), "target": self.wolf_ref}
        )
        self.assertIn("data-action-waiting", self.bench())
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        said = words().workbench
        instead = escape(said.nobody_to_attack.format(end_turn=said.end_turn_button))
        for state in ("the target fell while chosen", "no target was chosen"):
            with self.subTest(state):
                bench = self.bench()
                self.assertNotIn("data-action-waiting", bench)
                self.assertNotIn('id="expedition-action-form"', bench)
                self.assertIn(
                    instead,
                    found(r'(?<=id="expedition-action-why-not">)[^<]*', bench),
                )
                self.assertIn('id="expedition-end-turn"', bench)
            self.post("workbench_choose", {**self.form(self.bench()), "actor": ""})
            self.post(
                "workbench_choose", {**self.form(self.bench()), "actor": self.kael_ref}
            )

    def test_before_an_actor_there_is_that_choice_alone_and_a_line_says_so(self):
        self.post("workbench_choose", {**self.form(self.bench()), "actor": ""})
        bench = self.bench()
        said = words().workbench
        self.assertIn('id="expedition-workbench-actor"', bench)
        self.assertNotIn('<select name="target"', bench)
        self.assertIn(
            'id="expedition-workbench-target-why-not">'
            f"{escape(said.choose_actor_first)}</p>",
            bench,
        )
        self.assertNotRegex(bench, 'name="(letter|response)"')

    def test_with_nobody_at_the_table_one_line_says_what_to_do(self):
        self.expedition.figures.all().delete()
        self.party.memberships.all().delete()
        bench = self.bench()
        self.assertIn(
            f'id="expedition-workbench-nobody">'
            f"{escape(words().workbench.nobody_to_act)}</p>",
            bench,
        )
        self.assertNotRegex(bench, "<(select|input|form)")

    def test_a_choice_posted_draws_the_panel_again_with_the_boxes(self):
        bench = self.bench()
        fields = self.form(bench)
        answer = self.post("workbench_choose", {**fields, "actor": self.kael_ref})
        self.assertEqual(answer.status_code, 200)
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertIn('id="expedition-workbench-actor-box"', bench)
        self.assertRegex(bench, rf'<option value="{self.kael_ref}" selected')
        self.assertIn("data-strength=", bench)
        answer = self.post(
            "workbench_choose", {**self.form(bench), "target": self.wolf_ref}
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertIn('name="letter"', bench)
        self.assertIn('name="arc"', bench)
        # Issue #518: only the options that can be chosen are listed, none
        # disabled; one played at the table is left out. One aimed at nobody
        # that the dashboard takes is listed (issue #524).
        said = words().workbench
        self.expedition.refresh_from_db()
        read = workbench.reading(self.expedition, self.game_master)
        listed = re.findall(r'name="letter" value="([^"]+)"', bench)
        self.assertEqual(
            listed,
            [option.letter for option in (*read.shown_options, *read.shown_calls)],
        )
        self.assertTrue(listed)
        withheld = {option.letter: option.why_not for option in read.options}
        self.assertEqual(withheld["k"], "")
        self.assertIn('name="letter" value="k"', bench)
        self.assertIn(said.played_at_the_table, withheld.values())
        for letter in [letter for letter, why in withheld.items() if why]:
            with self.subTest(option=letter):
                self.assertNotIn(f'name="letter" value="{letter}"', bench)
        self.assertNotRegex(bench, r'name="letter"[^>]* disabled')
        self.assertNotIn(escape(said.played_at_the_table), bench)

    def assert_reads_as_issue_595_asks(self, bench: str) -> None:
        """With the attack chosen: its details are in the option itself, once,
        with where its bonus comes from under them there and nowhere else;
        the response says what the attack needs; and "TN" is nowhere."""
        self.expedition.refresh_from_db()
        read = workbench.reading(self.expedition, self.game_master)
        assert read.exchange is not None
        attack = next(option for option in read.shown_options if option.attack)
        chosen = found(rf'<label[^>]*data-option="{attack.letter}".*?</label>', bench)
        for said, times in (
            (attack.name, 1),
            (attack.details, 1),
            (read.exchange.breakdown, 1),
        ):
            with self.subTest(said=said):
                self.assertEqual(chosen.count(escape(said)), times)
                self.assertEqual(bench.count(escape(said)), times)
        self.assertIn(
            f'aria-labelledby="expedition-option-{attack.letter}-name"', chosen
        )
        self.assertNotIn("<strong", chosen)
        for response in read.shown_responses:
            entry = found(
                rf'<label[^>]*data-response="{response.value}".*?</label>', bench
            )
            self.assertIn(escape(response.needs), entry)
        self.assertNotRegex(bench, r"\bTN\b")

    def test_the_page_draws_only_what_can_be_chosen(self):
        """Issue #518 on the page: the attack reads as an attack, no option
        or response is drawn disabled, and with nothing the workbench can
        take one line says so in place of the options."""
        said = words().workbench
        bench = self.bench()
        answer = self.post(
            "workbench_choose", {**self.form(bench), "actor": self.kael_ref}
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        answer = self.post(
            "workbench_choose", {**self.form(bench), "target": self.wolf_ref}
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        attack = found(r"<label[^>]*data-option-attack>.*?</label>", bench)
        self.assertIn(escape(words().combat_panel.attack_name.split("{")[0]), attack)
        letter = re.search(r'name="letter" value="([^"]+)"', attack)
        assert letter is not None
        answer = self.post(
            "workbench_choose", {**self.form(bench), "letter": letter.group(1)}
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assert_reads_as_issue_595_asks(bench)
        self.assertIn('data-response="none"', bench)
        self.assertNotIn(f'data-response="{DODGING}"', bench)
        self.assertNotRegex(bench, r'name="(letter|response)"[^>]* disabled')
        # From three hexes the blow is a charge, moved at the table, and
        # nothing else is one the dashboard resolves (forced: a Dodge from a
        # range always is). The Game Master's call is apart from them.
        with mock.patch.object(combat, "ON_THE_DASHBOARD", frozenset()):
            answer = self.post(
                "workbench_choose", {**self.form(bench), "letter": "", "range": "3"}
            )
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertEqual(
            re.findall(r'name="letter" value="([^"]+)"', bench),
            [free_options.GOES_DOWN],
        )
        self.assertIn(
            f'id="expedition-workbench-options-why-not">{escape(said.options_none)}<',
            bench,
        )

    @with_fixed_wording
    def test_the_breakdown_is_under_the_attack_chosen_and_each_cost_is_said(self):
        """A bow in melee has two attacks listed, the last shot and the
        strike hand to hand, which drops the bow (#595)."""
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": "longbow", "quantity": 1}]
        )
        for chosen in ({"actor": self.kael_ref}, {"target": self.wolf_ref}):
            self.post("workbench_choose", {**self.form(self.bench()), **chosen})
        marked = 'id="expedition-workbench-breakdown"'
        self.assertNotIn(marked, self.bench())
        read = workbench.reading(self.expedition, self.game_master)
        attacks = [option for option in read.shown_options if option.aimed]
        self.assertEqual(len(attacks), 2)
        for attack in attacks:
            self.post(
                "workbench_choose",
                {**self.form(self.bench()), "letter": attack.letter},
            )
            bench = self.bench()
            read = workbench.reading(self.expedition, self.game_master)
            assert read.exchange is not None and read.exchange.breakdown
            costs = []
            for option in read.shown_options:
                label = found(
                    rf'<label[^>]*data-option="{option.letter}".*?</label>', bench
                )
                with self.subTest(chosen=attack.letter, option=option.letter):
                    is_chosen = option.letter == attack.letter
                    self.assertEqual(marked in label, is_chosen)
                    self.assertEqual(
                        escape(read.exchange.breakdown) in label, is_chosen
                    )
                    if option.cost:
                        costs.append(option.letter)
                        said = words().combat_panel.option_cost
                        self.assertIn(escape(said.format(cost=option.cost)), label)
            self.assertTrue(costs)

    def test_a_fallen_fighter_is_not_drawn_in_select_target(self):
        self.post(
            "workbench_choose", {**self.form(self.bench()), "actor": self.kael_ref}
        )
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        bench = self.bench()
        targets = found(r'<select name="target".*?</select>', bench)
        self.assertNotIn(f'value="{self.wolf_ref}"', targets)
        self.assertNotIn(" disabled>", targets)
        actors = found(r'<select name="actor".*?</select>', bench)
        self.assertNotIn(f'value="{self.wolf_ref}"', actors)

    def test_a_stale_choice_is_refused_and_the_panel_drawn_again(self):
        fields = self.form(self.bench())
        self.post("workbench_choose", {**fields, "actor": self.kael_ref})
        answer = self.post("workbench_choose", {**fields, "actor": self.wolf_ref})
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json()["error"], words().refusals.workbench_moved_on)
        self.assertIn("combat", answer.json()["panels"])

    def test_next_actor_from_the_page(self):
        bench = self.bench()
        seen = re.search(
            r'workbench/next-actor/".*?name="seen" value="([^"]*)"', bench, re.S
        )
        assert seen is not None
        answer = self.post("workbench_next_actor", {"seen": seen.group(1)})
        self.assertEqual(answer.status_code, 200)
        self.assertRegex(
            self.bench(answer.json()["panels"]["combat"]),
            r'<option value="[^"]+" selected',
        )

    def test_a_player_reaches_neither(self):
        self.switch_to(self.player)
        for name in (
            "workbench_choose",
            "workbench_next_actor",
            "action_change",
            "action_roll",
            "action_throw",
            "action_accept",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.post(name, {"seen": ""}).status_code, 403)
