"""The response shown is the response kept (tarmar-studio #539), and the
boxes under the two lists say what to choose first (#542).

A target already defending or dodging is shown with that stance as their
response before anything is chosen. These tests hold a Resolve and a die to
keeping what is shown, though the Game Master touched no response, and hold
the stance to being offered even when the target's own menu does not.
"""

from django.utils.html import escape

from expeditions import combat, workbench
from expeditions.models import Pairing, Seat
from expeditions.resolve import PAYLOAD_SETUP
from expeditions.seating import DEFENDING, DODGING, seated
from expeditions.wording import words

from .test_encounter_views import found
from .test_resolve import Named
from .test_workbench import WorkbenchPanelTestCase
from .test_workbench_resolve import DAMAGE_FACE, ResolveTestCase

#: The seat flag each stance sets, as (defending, dodging).
STANCES = {DEFENDING: (True, False), DODGING: (False, True)}


class AStanceAlreadyHeldTestCase(ResolveTestCase):
    """Kael's attack on the wolf, who may hold a stance already. The menu of
    a figure that holds one does not offer to take it again."""

    def takes(self, stance: str) -> None:
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, stance, True
        )

    def wolf_stance(self) -> tuple[bool, bool]:
        figure = seated(Seat.objects.get(figure=self.wolf), combat.ATTACKER_ID)
        return figure.defending, figure.dodging

    def attack_chosen(self) -> workbench.WorkbenchReading:
        """Kael's attack on the wolf chosen, and no response touched."""
        self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=self.wolf_ref)
        return self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=self.the_attack(read).letter,
        )

    def target_number(self, response: str) -> int:
        """The attack's Target Number with a response, as the page reads it."""
        read = self.read()
        choice = next(one for one in read.responses if one.value == response)
        assert read.exchange is not None
        priced = combat.read_exchange(
            read.exchange.pairing, letter=read.letter, response=response
        )
        assert priced.target_number is not None and priced.bonus is not None
        self.assertEqual(
            choice.needs, combat.needs_words(priced.target_number, priced.bonus)
        )
        return priced.target_number


class TheStanceShownIsKeptTest(AStanceAlreadyHeldTestCase):
    def test_the_stance_held_is_offered_and_shown_chosen(self):
        for stance in STANCES:
            with self.subTest(stance=stance):
                self.takes(stance)
                read = self.attack_chosen()
                self.assertEqual(read.response, stance)
                self.assertEqual(read.dice_why_not, "")
                held = next(one for one in read.shown_responses if one.chosen)
                self.assertEqual((held.value, held.why_not), (stance, ""))
                assert read.exchange is not None
                self.assertEqual(
                    read.exchange.target_number, self.target_number(stance)
                )

    def test_a_stance_neither_held_nor_on_the_menu_is_still_not_offered(self):
        """The engine offers a wolf hand to hand no Dodge."""
        read = self.attack_chosen()
        self.assertNotIn(DODGING, [one.value for one in read.shown_responses])

    def test_resolve_with_no_response_touched_keeps_it_and_undo_hands_all_back(self):
        for stance, flags in STANCES.items():
            with self.subTest(stance=stance):
                self.takes(stance)
                self.attack_chosen()
                event = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
                self.assertNotIn(combat.SETUP_STANCE, event.payload[PAYLOAD_SETUP])
                self.assertEqual(self.wolf_stance(), flags)
                self.undo_last()
                self.assertEqual(self.wolf_stance(), flags)
                self.assertFalse(Pairing.objects.exists())
                read = self.read()
                self.assertEqual(
                    (read.actor, read.target), (self.kael_ref, self.wolf_ref)
                )

    def test_the_blow_is_priced_against_the_defence(self):
        """One short of what the defended wolf needs misses, though the
        same throw would hit it undefended."""
        self.takes(DEFENDING)
        self.attack_chosen()
        face = self.hit() - 1
        self.assertGreater(
            self.target_number(DEFENDING), self.target_number(workbench.RESPONSE_NONE)
        )
        event = self.resolve_now(Named((face,)))
        self.wolf.refresh_from_db()
        self.assertEqual((self.wolf.fatigue_damage, self.wolf.body_damage), (0, 0))
        self.assertTrue(any(f"[{face}]" in line for line in event.lines))

    def test_roll_for_me_then_resolve_keeps_it_and_undo_hands_all_back(self):
        self.takes(DEFENDING)
        self.attack_chosen()
        face = self.hit()
        self.roll(Named((face,), (DAMAGE_FACE,)))
        pairing = Pairing.objects.get()
        self.assertEqual(pairing.held_response, DEFENDING)
        self.assertNotIn(combat.SETUP_STANCE, pairing.held_setup)
        self.assertEqual(self.wolf_stance(), STANCES[DEFENDING])
        read = self.read()
        self.assertEqual(read.response, DEFENDING)
        assert read.outcome is not None
        self.resolve_now()
        self.assertEqual(self.wolf_stance(), STANCES[DEFENDING])
        self.undo_last()
        self.assertEqual(self.wolf_stance(), STANCES[DEFENDING])
        self.assertFalse(Pairing.objects.exists())

    def test_none_is_still_the_way_to_drop_it(self):
        self.takes(DEFENDING)
        read = self.attack_chosen()
        read = self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=read.letter,
            response=workbench.RESPONSE_NONE,
        )
        self.assertEqual(read.response, workbench.RESPONSE_NONE)
        event = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertIn(combat.SETUP_STANCE, event.payload[PAYLOAD_SETUP])
        self.assertEqual(self.wolf_stance(), (False, False))
        self.undo_last()
        self.assertEqual(self.wolf_stance(), STANCES[DEFENDING])


class AStanceSwappedTest(ResolveTestCase):
    def test_defend_chosen_over_a_dodge_held_and_undo_hands_the_dodge_back(self):
        """Kael can do both: the one chosen replaces the one held."""
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DODGING, True
        )
        self.assertEqual(self.kael_stance(), STANCES[DODGING])
        self.chosen(DEFENDING)
        event = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertIn(combat.SETUP_STANCE, event.payload[PAYLOAD_SETUP])
        self.assertEqual(self.kael_stance(), STANCES[DEFENDING])
        self.undo_last()
        self.assertEqual(self.kael_stance(), STANCES[DODGING])


class WhatToChooseFirstTest(WorkbenchPanelTestCase):
    def boxes(self) -> tuple[str, str]:
        """The options box and the response box, as the page draws them."""
        bench = self.bench()
        options, responses = (
            found(rf'<fieldset[^>]*id="{name}".*?</fieldset>', bench)
            for name in (
                "expedition-workbench-options",
                "expedition-workbench-responses",
            )
        )
        return options, responses

    def test_both_boxes_say_to_choose_an_actor_then_the_target(self):
        said = words().workbench
        for given, wanted in (
            ({}, said.choose_actor_first),
            ({"actor": self.kael_ref}, said.choose_target_first),
        ):
            with self.subTest(given=given):
                if given:
                    self.post("workbench_choose", {**self.form(self.bench()), **given})
                for box in self.boxes():
                    self.assertIn(escape(wanted), box)
                    self.assertRegex(box, r"^<fieldset[^>]* disabled")
