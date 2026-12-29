"""The response shown is the response kept (tarmar-studio #539), and the
boxes under the two lists say what to choose first (#542). A response that
would change nothing about the attack is not offered (#582).

A target already defending or dodging is shown with that stance as their
response before anything is chosen. These tests hold a Resolve and a die to
keeping what is shown, though the Game Master touched no response, and hold
the stance to being offered even when the target's own menu does not.

What is shown is the last thing done about it (#546): a response chosen on
the workbench stands until the target's stance changes by a later act,
whichever way it changes, and one that nobody chose is never kept as chosen.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from django.utils.html import escape

from characters.models import Character
from expeditions import combat, workbench
from expeditions.models import ARC_REAR, Pairing, Seat
from expeditions.resolve import PAYLOAD_SETUP
from expeditions.seating import DEFENDING, DODGING, seated
from expeditions.services import ExpeditionRefusal
from expeditions.wording import words

from .helpers import response_wanted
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
        # A seat an undo has handed back holds no stance.
        seat = Seat.objects.filter(figure=self.wolf).first() or Seat(figure=self.wolf)
        figure = seated(seat, combat.ATTACKER_ID)
        return figure.defending, figure.dodging

    def lets_go(self, stance: str) -> None:
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, stance, False
        )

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
            choice.needs,
            combat.response_needs_words(priced.target_number, priced.bonus),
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
        """The engine offers a wolf in melee no Dodge."""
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


class TheLastActIsShownTestCase(AStanceAlreadyHeldTestCase):
    """Kael's attack on the wolf again, the workbench sending every control
    it shows with each change, as the page's form does."""

    def change(self, **given: str) -> workbench.WorkbenchReading:
        """Change one control: the rest go with it as they are shown."""
        read = self.read()
        shown = {
            workbench.ACTOR: read.actor,
            workbench.TARGET: read.target,
            workbench.ARC: read.arc,
            workbench.RANGE: "" if read.range_hexes is None else str(read.range_hexes),
            workbench.MODIFIER: str(read.modifier),
        }
        # A set of radio buttons with none checked sends nothing.
        if read.letter:
            shown[workbench.LETTER] = read.letter
        if read.response:
            shown[workbench.RESPONSE] = read.response
        return self.choose(**{**shown, **given})

    def answers(self, response: str) -> None:
        """Choose the target's response on the workbench. One shown already
        is not there to be chosen, so another is chosen first."""
        if self.read().response == response:
            other = DEFENDING if response != DEFENDING else workbench.RESPONSE_NONE
            self.change(response=other)
        self.assertEqual(self.change(response=response).response, response)
        self.assertEqual(self.draft().response, response)

    def change_each_fact(self, response: str, kept: str) -> None:
        """Change the modifier, the arc and the range, and each back: the
        draft keeps the response given throughout, and with the attack
        priced as it was the workbench shows the one given."""
        for fact, value in (
            (workbench.MODIFIER, "2"),
            (workbench.ARC, ARC_REAR),
            (workbench.RANGE, "1"),
        ):
            with self.subTest(fact=fact, response=response):
                before = self.read()
                was = {
                    workbench.MODIFIER: str(before.modifier),
                    workbench.ARC: before.arc,
                    workbench.RANGE: "",
                }[fact]
                self.change(**{fact: value})
                self.assertEqual(self.draft().response, kept)
                self.assertEqual(self.change(**{fact: was}).response, response)
                self.assertEqual(self.draft().response, kept)

    @contextmanager
    def another_game_master(self) -> Iterator[None]:
        """Inside the block, the workbench is a second Game Master's."""
        first = self.game_master
        if not hasattr(self, "second"):
            self.second = self.create_dm(username="second-gm")
        self.game_master = self.second
        try:
            yield
        finally:
            self.game_master = first

    def second_shows(self) -> str:
        """The wolf's response as the second Game Master's workbench shows
        it."""
        with self.another_game_master():
            return self.read().response


class AResponseNobodyChoseTest(TheLastActIsShownTestCase):
    def test_a_fact_changed_leaves_a_stance_only_shown_out_of_the_draft(self):
        for stance in STANCES:
            self.takes(stance)
            self.attack_chosen()
            self.change_each_fact(response=stance, kept="")

    def test_the_issue_s_case_let_go_on_the_card_is_not_shown_nor_resolved(self):
        """Defend held, the modifier changed, then "Stop defending": nothing
        is chosen, Resolve asks for a response, and None leaves the wolf
        undefended."""
        self.takes(DEFENDING)
        self.attack_chosen()
        defended = self.change(modifier="1").exchange
        self.lets_go(DEFENDING)
        read = self.read()
        self.assertEqual(read.response, "")
        assert read.exchange is not None and defended is not None
        self.assertNotEqual(read.exchange.target_number, defended.target_number)
        wanted = response_wanted(self.wolf.display_name, DEFENDING)
        self.assertEqual(read.resolve_why_not, wanted)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_now()
        self.assertEqual(str(refused.exception), wanted)
        self.answers(workbench.RESPONSE_NONE)
        event = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertNotIn(combat.SETUP_STANCE, event.payload[PAYLOAD_SETUP])
        self.assertEqual(self.wolf_stance(), (False, False))

    def test_switched_to_dodge_on_the_card_resolve_keeps_the_dodge(self):
        self.takes(DEFENDING)
        self.attack_chosen()
        self.change(modifier="1")
        self.takes(DODGING)
        read = self.read()
        self.assertEqual(read.response, DODGING)
        assert read.exchange is not None
        self.assertEqual(read.exchange.target_number, self.target_number(DODGING))
        event = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertNotIn(combat.SETUP_STANCE, event.payload[PAYLOAD_SETUP])
        self.assertEqual(self.wolf_stance(), STANCES[DODGING])


class AResponseChosenTest(TheLastActIsShownTestCase):
    def test_it_outlasts_a_later_change_of_a_fact(self):
        self.takes(DEFENDING)
        self.attack_chosen()
        for response in (workbench.RESPONSE_NONE, DEFENDING):
            self.answers(response)
            self.change_each_fact(response=response, kept=response)

    def test_a_later_act_on_the_card_wins_over_it(self):
        """Each stance let go or switched on the card after a response was
        chosen here, and one let go and taken up again."""
        for response in (workbench.RESPONSE_NONE, DEFENDING):
            for act, shown in (
                (lambda: self.lets_go(DEFENDING), ""),
                (lambda: self.takes(DODGING), DODGING),
                (
                    lambda: (self.lets_go(DEFENDING), self.takes(DEFENDING)),
                    DEFENDING,
                ),
            ):
                with self.subTest(response=response, shown=shown):
                    self.takes(DEFENDING)
                    self.attack_chosen()
                    self.answers(response)
                    act()
                    self.assertEqual(self.read().response, shown)
                    self.choose(actor="")

    def test_a_change_of_the_card_that_is_no_stance_leaves_it(self):
        self.takes(DEFENDING)
        self.attack_chosen()
        self.answers(workbench.RESPONSE_NONE)
        for change in (self.takes, self.lets_go):
            change(combat.PRONE)
            self.assertEqual(self.draft().response, workbench.RESPONSE_NONE)
        self.assertEqual(self.read().response, workbench.RESPONSE_NONE)

    def test_start_over_leaves_it_chosen_though_the_stance_is_handed_back(self):
        """Holding the first die made it the wolf's stance, and Start over
        hands the stance back: neither is a later act than the choice."""
        self.takes(DEFENDING)
        self.attack_chosen()
        self.answers(workbench.RESPONSE_NONE)
        self.state(self.hit())
        self.assertEqual(self.wolf_stance(), (False, False))
        pairing = Pairing.objects.get()
        combat.start_over(
            self.expedition.pk,
            self.game_master,
            pairing.pk,
            combat.stated_mark(pairing.stated),
        )
        self.assertEqual(self.wolf_stance(), STANCES[DEFENDING])
        self.assertEqual(self.read().response, workbench.RESPONSE_NONE)

    def test_a_stance_changed_while_dice_are_held_wins_once_they_are_let_go(self):
        self.attack_chosen()
        self.answers(DEFENDING)
        self.state(self.hit())
        self.takes(DODGING)
        pairing = Pairing.objects.get()
        combat.start_over(
            self.expedition.pk,
            self.game_master,
            pairing.pk,
            combat.stated_mark(pairing.stated),
        )
        self.assertEqual(self.wolf_stance(), STANCES[DODGING])
        self.assertEqual(self.read().response, DODGING)


class EveryWayAStanceChangesTest(TheLastActIsShownTestCase):
    """A response a second Game Master chose for the wolf gives way to every
    later change of its stance, whichever way the stance changed."""

    def the_second_answers(self, response: str) -> None:
        with self.another_game_master():
            self.attack_chosen()
            self.answers(response)

    def test_a_response_another_game_master_commits_and_its_undo(self):
        self.the_second_answers(workbench.RESPONSE_NONE)
        self.attack_chosen()
        self.answers(DEFENDING)
        self.assertEqual(self.second_shows(), workbench.RESPONSE_NONE)
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertEqual(self.wolf_stance(), STANCES[DEFENDING])
        self.assertEqual(self.second_shows(), DEFENDING)
        with self.another_game_master():
            self.answers(workbench.RESPONSE_NONE)
        self.undo_last()
        self.assertEqual(self.wolf_stance(), (False, False))
        self.assertEqual(self.second_shows(), "")

    def test_the_fighter_s_own_action_and_its_undo(self):
        """The wolf, set against nobody, takes Dodge as its own action."""
        self.the_second_answers(workbench.RESPONSE_NONE)
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=workbench.NOBODY)
        for option in read.shown_options:
            read = self.choose(
                actor=self.wolf_ref, target=workbench.NOBODY, letter=option.letter
            )
            workbench.resolve_chosen(
                self.expedition.pk, self.game_master, read.mark, 0, ""
            )
            if any(self.wolf_stance()):
                break
            self.undo_last()
        self.assertEqual(self.wolf_stance(), STANCES[DODGING])
        self.assertEqual(self.second_shows(), DODGING)
        with self.another_game_master():
            self.answers(workbench.RESPONSE_NONE)
        self.undo_last()
        self.assertEqual(self.second_shows(), "")

    def test_a_new_turn(self):
        self.takes(DEFENDING)
        self.the_second_answers(DEFENDING)
        self.next_turn()
        self.assertEqual(self.wolf_stance(), (False, False))
        self.assertEqual(self.second_shows(), "")

    def test_a_fall_and_its_undo(self):
        """Brought down by a blow, the wolf is no target, and nothing is
        shown for it. A fall does not change the stance the table holds for
        it: back on its feet by the undo, it defends as before, and the
        response chosen since it took that stance is still the last act."""
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum - 1
        self.wolf.save(update_fields=["fatigue_damage"])
        self.takes(DEFENDING)
        self.the_second_answers(workbench.RESPONSE_NONE)
        self.attack_chosen()
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        with self.another_game_master():
            self.assertEqual((self.read().target, self.read().response), ("", ""))
        self.assertEqual(self.wolf_stance(), (False, False))
        self.undo_last()
        self.assertEqual(self.wolf_stance(), STANCES[DEFENDING])
        self.assertEqual(self.second_shows(), workbench.RESPONSE_NONE)


class AStanceChangedUnderAPageTest(TheLastActIsShownTestCase):
    """A page still showing a stance let go of in another tab."""

    def test_neither_a_change_nor_a_resolve_from_it_is_taken(self):
        for stance_since in ("", DODGING):
            with self.subTest(since=stance_since):
                self.takes(DEFENDING)
                read = self.attack_chosen()
                seen, held, asked = self.shown()
                if stance_since:
                    self.takes(stance_since)
                else:
                    self.lets_go(DEFENDING)
                for press in (
                    lambda seen=seen, letter=read.letter: workbench.choose(
                        self.expedition.pk,
                        self.game_master,
                        seen,
                        {
                            workbench.LETTER: letter,
                            workbench.RESPONSE: DEFENDING,
                            workbench.MODIFIER: "1",
                        },
                    ),
                    lambda seen=seen, held=held, asked=asked: workbench.resolve_chosen(
                        self.expedition.pk, self.game_master, seen, held, asked
                    ),
                ):
                    with self.assertRaises(ExpeditionRefusal) as refused:
                        press()
                    self.assertEqual(
                        str(refused.exception), words().refusals.workbench_moved_on
                    )
                self.assertEqual(self.draft().response, "")
                self.assertEqual(self.read().response, stance_since)
                self.choose(actor="")


class TheFormSendsWhatItShowsTest(WorkbenchPanelTestCase):
    def test_the_modifier_changed_on_the_page_chooses_no_response(self):
        """The page's own form, Defend checked in it because the wolf holds
        it; let go of on the wolf's card, the page checks nothing."""
        stance = {"fighter": self.wolf_ref, "stance": DEFENDING}
        self.post("stance", {**stance, "taken": "1"})
        bench = self.bench()
        for given in (
            {"actor": self.kael_ref},
            {"target": self.wolf_ref},
            {"letter": "the attack"},
            {"modifier": "2"},
        ):
            if "letter" in given:
                self.expedition.refresh_from_db()
                exchange = workbench.reading(self.expedition, self.game_master).exchange
                assert exchange is not None
                given = {"letter": exchange.priced_letter}
            answer = self.post("workbench_choose", {**self.form(bench), **given})
            self.assertEqual(answer.status_code, 200)
            bench = self.bench(answer.json()["panels"]["combat"])
        self.assertEqual(self.form(bench)["response"], DEFENDING)
        self.assertEqual(self.form(bench)["modifier"], "2")
        answer = self.post("stance", {**stance, "taken": "0"})
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertNotIn("response", self.form(bench))


class AResponseThatChangesNothingTest(AStanceAlreadyHeldTestCase):
    """A response is offered when the rules engine reads another blow with it
    than without, and not when it reads the same (#582)."""

    def attacks(
        self, target: str, *, weapon: str = "broadsword", hexes_away: str = ""
    ) -> workbench.WorkbenchReading:
        """Kael, that weapon in hand, about to attack that far away."""
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": weapon, "quantity": 1}]
        )
        self.choose(actor="")
        self.choose(actor=self.kael_ref)
        self.choose(actor=self.kael_ref, target=target)
        read = self.choose(actor=self.kael_ref, target=target, range=hexes_away)
        return self.choose(
            actor=self.kael_ref, target=target, letter=self.the_attack(read).letter
        )

    def shown(self, read: workbench.WorkbenchReading) -> list[str]:
        return [one.value for one in read.shown_responses]

    def test_against_a_shot_there_is_dodge_and_no_defend(self):
        mira_ref = combat.member_ref(self.mira.pk)
        read = self.attacks(mira_ref, weapon="longbow", hexes_away="5")
        self.assertEqual(self.shown(read), [workbench.RESPONSE_NONE, DODGING])
        needs = {one.value: one.needs for one in read.responses}
        self.assertEqual(needs[DEFENDING], needs[workbench.RESPONSE_NONE])
        self.assertNotEqual(needs[DODGING], needs[workbench.RESPONSE_NONE])

    def test_one_on_the_target_s_menu_that_changes_nothing_is_not_offered(self):
        """Beside the archer the engine lets the target Defend, which a shot
        does not heed; and against a spear Dodge, which a blow does not. One
        posted all the same is refused in words."""
        said = words().workbench
        for weapon, hexes_away, stance, name in (
            ("longbow", "1", DEFENDING, said.response_defending),
            ("spear", "", DODGING, said.response_dodging),
        ):
            with self.subTest(weapon=weapon):
                read = self.attacks(self.wolf_ref, weapon=weapon, hexes_away=hexes_away)
                self.assertEqual(self.shown(read), [workbench.RESPONSE_NONE])
                held = next(one for one in read.responses if one.value == stance)
                self.assertEqual(
                    held.why_not,
                    said.response_changes_nothing.format(
                        name=self.wolf.display_name, response=name
                    ),
                )
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.choose(
                        actor=self.kael_ref,
                        target=self.wolf_ref,
                        letter=read.letter,
                        response=stance,
                    )
                self.assertEqual(str(refused.exception), held.why_not)

    def test_one_that_raises_a_number_already_at_its_limit_is_not_offered(self):
        """Only a natural 20 hits, with the response or without."""
        self.attacks(self.wolf_ref)
        letter = self.read().letter
        read = self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=letter,
            modifier=str(-combat.MAX_SITUATIONAL),
        )
        assert read.exchange is not None
        self.assertEqual(read.exchange.face, 20)
        self.assertGreater(
            self.target_number(DEFENDING), self.target_number(workbench.RESPONSE_NONE)
        )
        self.assertEqual(self.shown(read), [workbench.RESPONSE_NONE])

    def test_against_a_blow_there_is_defend_and_no_dodge_for_man_or_beast(self):
        for target in (self.wolf_ref, combat.member_ref(self.mira.pk)):
            with self.subTest(target=target):
                read = self.attacks(target)
                self.assertEqual(self.shown(read), [workbench.RESPONSE_NONE, DEFENDING])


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
            ({"actor": ""}, said.choose_actor_first),
            ({"actor": self.kael_ref}, said.choose_target_first),
        ):
            with self.subTest(given=given):
                self.post("workbench_choose", {**self.form(self.bench()), **given})
                for box in self.boxes():
                    self.assertIn(escape(wanted), box)
                    self.assertNotIn("<input", box)
