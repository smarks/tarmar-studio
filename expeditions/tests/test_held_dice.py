"""Dice held on a pairing by the release before the Action Resolution panel
(tarmar-studio #427, #594), and the dice the dashboard answers the engine with.

That release may still run beside this one while a deploy goes out. What it
holds is read by nothing here, so it locks nothing; the first press that
changes the fight lets it go, hands back what was set up to hold it, and says
so in the log.
"""

import re
from dataclasses import asdict
from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase
from django.utils import timezone
from django.utils.html import escape

from characters.models import Character
from expeditions import action_due, combat, workbench
from expeditions.dice import DieOwed, HeldDice, HeldDie, KeptRolls
from expeditions.models import (
    KIND_DICE_SET_ASIDE,
    ActionDue,
    Pairing,
    RollDue,
    Seat,
)
from expeditions.seating import DEFENDING, DODGING, PRONE, seated
from expeditions.services import ExpeditionRefusal
from expeditions.table import play
from expeditions.wording import words

from .helpers import (
    action_form,
    boxes_in_use,
    pair,
    set_facts,
)
from .older_release import hold_the_old_way
from .test_encounter_views import found
from .test_refine import form_fields
from .test_resolve import Named
from .test_workbench import WorkbenchPanelTestCase, WorkbenchTestCase


class HeldDiceTestCase(WorkbenchTestCase):
    """The wolf against Kael, who may Defend or Dodge."""

    def chosen(self, response: str = workbench.RESPONSE_NONE) -> str:
        """Choose the wolf's attack on Kael and Kael's response; the letter."""
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref)
        letter = self.the_attack(read).letter
        self.choose(actor=self.wolf_ref, target=self.kael_ref, letter=letter)
        read = self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=response,
        )
        self.assertEqual(read.response, response)
        self.assertEqual(workbench.action_why_not(read), "")
        return letter

    def hit(self) -> int:
        """A face of the d20 that hits, short of the natural 20's confirm."""
        read = self.read()
        assert read.exchange is not None and read.exchange.face is not None
        self.assertLess(read.exchange.face, 20)
        return read.exchange.face

    def pairing(self) -> Pairing:
        """The wolf's pairing against Kael."""
        return Pairing.objects.get(attacker__figure=self.wolf, target__member=self.kael)

    def kael_stance(self) -> tuple[bool, bool]:
        figure = seated(Seat.objects.get(member=self.kael), combat.ATTACKER_ID)
        return figure.defending, figure.dodging


class LettingGoTest(HeldDiceTestCase):
    """What the first press hands back (expeditions.combat.let_go_of_old_dice)."""

    def hold(self, *held: HeldDie) -> Pairing:
        return hold_the_old_way(
            self.expedition.pk, self.game_master, *(held or (HeldDie(self.hit()),))
        )

    def let_go(self) -> Any:
        """Let the dice go, and the line that says so."""
        combat.let_go_of_old_dice(self.expedition.pk, self.game_master)
        self.assertFalse(Pairing.objects.exclude(stated=[]).exists())
        return self.expedition.events.get(kind=KIND_DICE_SET_ASIDE)

    def left_table(self) -> str:
        return words().log.undo_left_table.format(name="Kael")

    def dodge(self) -> None:
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DODGING, True
        )

    def test_the_pairing_the_seats_and_the_stance_go_and_the_choices_stay(self):
        self.chosen(DEFENDING)
        self.assertFalse(Seat.objects.exists())
        self.hold(HeldDie(self.hit()), HeldDie(7, (3, 4)))
        self.assertEqual(self.kael_stance(), (True, False))
        line = self.let_go()
        self.assertEqual(
            line.message,
            words().log.dice_set_aside.format(
                attacker=self.wolf.display_name,
                target="Kael",
                totals=words().log.dice_set_aside_joiner.join(
                    map(str, (self.hit(), 7))
                ),
            ),
        )
        self.assertEqual((line.lines, line.undoable), ([], False))
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())
        read = self.read()
        self.assertEqual(read.response, DEFENDING)
        self.assertEqual(workbench.action_why_not(read), "")

    def test_they_lock_no_choice_while_they_are_held(self):
        """Read as if they were not there: any choice may be made, the
        distance of the two moved, and the dice of the action thrown."""
        letter = self.chosen()
        self.hold()
        pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        self.assertEqual(self.read().letter, letter)
        self.assertIsNotNone(action_due.throw(self.expedition.pk, self.game_master))
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref, range="3")
        self.assertEqual(read.range_hexes, 3)
        self.assertEqual(self.choose(actor=self.mira_ref).actor, self.mira_ref)
        combat.unpair(self.expedition.pk, self.game_master, self.pairing().pk)
        self.assertFalse(Pairing.objects.exclude(stated=[]).exists())

    def test_a_seat_another_tab_paired_since_is_kept(self):
        self.chosen()
        self.hold()
        pair(self.expedition.pk, self.mira_ref, self.wolf_ref)
        self.let_go()
        (left,) = Pairing.objects.all()
        self.assertEqual(left.attacker.member, self.mira)
        self.assertTrue(Seat.objects.filter(figure=self.wolf).exists())
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())

    def test_a_stance_changed_since_is_left_as_it_is_and_said(self):
        self.chosen(DEFENDING)
        self.hold()
        self.dodge()
        line = self.let_go()
        self.assertEqual(self.kael_stance(), (False, True))
        self.assertEqual(line.lines, [self.left_table()])

    def test_a_stance_held_before_the_response_is_put_back(self):
        """Kael dodging already, Defend chosen as his response: he has his
        Dodge back, not no stance at all."""
        self.dodge()
        self.chosen(DEFENDING)
        self.hold()
        self.assertEqual(self.kael_stance(), (True, False))
        line = self.let_go()
        self.assertEqual(self.kael_stance(), (False, True))
        self.assertEqual(line.lines, [])

    def test_a_prone_taken_over_their_defend_is_no_action_once_they_go(self):
        """Prone taken by hand over the Defend that was Kael's response: its
        line records the Defend, which it did not take. Once the dice go the
        Defend goes with them, and Kael has not acted."""
        self.chosen(DEFENDING)
        self.hold()
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, PRONE, True
        )
        self.let_go()
        self.assertEqual(self.kael_stance(), (False, False))
        self.choose(actor=self.kael_ref)
        self.assertEqual(self.read().actor_acted, "")

    def test_only_what_was_set_up_is_compared_and_handed_back(self):
        """The Defend is handed back though the rest of Kael's table state has
        changed since; the rest stays."""
        self.chosen(DEFENDING)
        self.hold()
        seat = Seat.objects.get(member=self.kael)
        seat.table_state = {**seat.table_state, PRONE: True}
        seat.save(update_fields=["table_state"])
        line = self.let_go()
        self.assertEqual(Seat.objects.get(pk=seat.pk).table_state, {PRONE: True})
        self.assertEqual(line.lines, [])

    def test_a_pairing_there_before_keeps_itself_and_gets_its_facts_back(self):
        made = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        set_facts(made.pk, arc=made.arc, range_hexes="", modifier=2)
        letter = self.chosen()
        self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
            modifier="-1",
        )
        self.hold()
        self.assertEqual(self.pairing().modifier, -1)
        self.let_go()
        self.assertEqual((self.pairing().pk, self.pairing().modifier), (made.pk, 2))

    def test_the_range_moved_on_the_reverse_pairing_is_handed_back(self):
        reverse = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        set_facts(reverse.pk, arc=reverse.arc, range_hexes=3, modifier=0)
        self.choose(actor=self.wolf_ref)
        self.choose(actor=self.wolf_ref, target=self.kael_ref)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref, range="")
        letter = self.the_attack(read).letter
        self.choose(actor=self.wolf_ref, target=self.kael_ref, letter=letter)
        self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        self.hold()
        reverse.refresh_from_db()
        self.assertIsNone(reverse.range_hexes)
        self.let_go()
        reverse.refresh_from_db()
        self.assertEqual(reverse.range_hexes, 3)

    def test_the_mark_of_a_sheet_changed_goes_with_them(self):
        """That release marks a pairing whose fighter's sheet was saved, by an
        update a copy read before it has not seen."""
        self.chosen()
        for read_before in (True, False):
            with self.subTest(read_before=read_before):
                copy = self.hold()
                Pairing.objects.update(sheet_changed_while_held=True)
                if not read_before:
                    copy = self.pairing()
                copy.stated, copy.modifier = [], 2
                # Saved for another fact, it leaves the dice and the mark.
                copy.save(update_fields=["modifier"])
                self.assertTrue(self.pairing().stated)
                self.assertTrue(self.pairing().sheet_changed_while_held)
                copy.save(update_fields=["stated"])
                kept = self.pairing()
                self.assertFalse(kept.sheet_changed_while_held)
                self.assertEqual(
                    (kept.held_letter, kept.held_faces, kept.held_setup), ("", [], {})
                )

    def test_a_fighter_fallen_since_they_were_held_is_no_hindrance(self):
        self.chosen()
        self.hold()
        Character.objects.filter(pk=self.kael.pk).update(
            is_alive=False, death_cause="a fall"
        )
        self.let_go()
        self.assertFalse(Pairing.objects.exists())


class HeldDiceAnswerTest(SimpleTestCase):
    def test_rolled_faces_that_no_longer_fit_the_roll_are_refused(self):
        dice = HeldDice([HeldDie(9, (4, 5))])
        with self.assertRaises(ExpeditionRefusal) as refused:
            dice.roll("1d20", purpose="attack")
        self.assertEqual(str(refused.exception), words().refusals.held_faces_do_not_fit)

    def test_without_a_roller_a_die_past_those_held_is_owed(self):
        dice = HeldDice([HeldDie(12)])
        self.assertEqual(dice.roll("1d20", purpose="attack").total, 12)
        with self.assertRaises(DieOwed) as owed:
            dice.roll("2d6+1", purpose="damage")
        self.assertEqual(owed.exception.owed.dice, "2d6")
        self.assertEqual(owed.exception.owed.modifier, 1)


class TypedAndRolledTest(HeldDiceTestCase):
    def test_rolled_faces_and_the_same_total_typed_play_the_same(self):
        """A die the site rolled and the same total typed in leave the two
        figures the same."""
        letter = self.chosen()
        pairing = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        rolled = KeptRolls(Named((self.hit(),), (3,)))
        after = []
        for dice in (
            lambda: rolled,
            lambda: HeldDice(rolled.held),
            lambda: HeldDice([HeldDie(die.total) for die in rolled.held]),
        ):
            table, option = combat.laid_attack(pairing, letter)
            attacker, target = table.state.combatants[:2]
            play(
                table.state,
                attacker,
                option,
                dice(),
                modifier=pairing.modifier,
            )
            after.append((asdict(attacker), asdict(target)))
        self.assertEqual(len(rolled.held), 2)
        self.assertEqual(after[1], after[0])
        self.assertEqual(after[2], after[0])


class HeldDicePanelTestCase(WorkbenchPanelTestCase):
    def chosen(self) -> str:
        """The wolf's attack on Kael chosen, no response, and its dice thrown
        as the last choice throws them; the bench drawn."""
        self.expedition.refresh_from_db()
        seen = workbench.reading(self.expedition, self.game_master).mark
        workbench.choose(
            self.expedition.pk, self.game_master, seen, {"actor": self.wolf_ref}
        )
        for given in (
            {"target": self.kael_ref},
            {"letter": None},
            {"response": workbench.RESPONSE_NONE},
        ):
            read = workbench.reading(self.expedition, self.game_master)
            if "letter" in given:
                exchange = read.exchange
                assert exchange is not None
                given = {"letter": exchange.priced_letter}
            workbench.choose(
                self.expedition.pk,
                self.game_master,
                read.mark,
                {"actor": self.wolf_ref, **given},
            )
        action_due.throw(self.expedition.pk, self.game_master)
        return self.bench()


class ActionDicePanelTest(HeldDicePanelTestCase):
    """The action's dice on the page, which lock none of its choices; and
    dice held the old way, let go (issue #594)."""

    def setUp(self):
        """The turn's initiative in: the workbench's is the one roll due."""
        super().setUp()
        self.roll_initiative_as_shown()

    def sent(self, bench: str) -> dict[str, str]:
        return form_fields(boxes_in_use(action_form(bench)))

    def the_box(self, bench: str) -> str:
        """The attack's number, as its box shows it."""
        return self.sent(bench)["total:1-attack-1"]

    def typed(self, total: int) -> str:
        """The wolf's attack on Kael chosen and its number typed; the bench."""
        fields = self.sent(self.chosen())
        answer = self.post("action_change", {**fields, "total:1-attack-1": total})
        self.assertEqual(answer.status_code, 200)
        return self.bench(answer.json()["panels"]["combat"])

    def held_the_old_way(self) -> None:
        """The wolf's die held on its pairing with Kael, as the release
        before held one typed in."""
        self.chosen()
        hold_the_old_way(self.expedition.pk, self.game_master, HeldDie(20))
        self.assertTrue(Pairing.objects.exclude(stated=[]).exists())

    def test_the_actor_felled_the_page_says_only_why(self):
        self.typed(20)
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        bench = self.bench()
        said = words().workbench
        self.assertNotIn('id="expedition-workbench-held"', bench)
        down = words().combat_panel.is_down.format(name=self.wolf.display_name)
        self.assertIn(down, self.why_no_accept(bench))
        self.assert_the_action_waits(bench, self.why_no_accept(bench))
        for unhelpful in (said.choose_option_first, said.options_none):
            self.assertNotIn(escape(unhelpful), bench)
        self.assertRegex(
            bench,
            rf'id="expedition-workbench-responses-why-not">{re.escape(escape(down))}',
        )

    def test_a_number_typed_on_the_page_is_kept_and_locks_no_choice(self):
        bench = self.typed(20)
        self.assertEqual(self.the_box(bench), "20")
        self.assertFalse(Pairing.objects.exists())
        for drawn in (bench, self.bench()):
            choices = found(
                r'<form[^>]*id="expedition-workbench-form".*?</form>', drawn
            )
            for name in ("actor", "target", "arc"):
                self.assertIn(f'<select name="{name}"', choices)
            for name in ("range", "modifier", "letter", "response"):
                self.assertRegex(choices, rf'<input type="\w+" name="{name}"')
            self.assertNotIn("expedition-chosen-value", choices)
            self.assertNotIn("expedition-option-held", choices)
            self.assertIn('id="expedition-workbench-next-actor"', drawn)
        # A modifier moves the number needed, and keeps the number typed.
        moved = self.choose_on_the_page(bench, modifier="-1")
        self.assertEqual(self.the_box(moved), "20")

    def choose_on_the_page(self, bench: str, **given: str) -> str:
        answer = self.post("workbench_choose", {**self.form(bench), **given})
        self.assertEqual(answer.status_code, 200, answer.content)
        return self.bench(answer.json()["panels"]["combat"])

    def test_roll_from_the_page_throws_again_and_holds_nothing(self):
        fields = self.sent(self.chosen())
        roll = {**fields, "slot": "1-attack-1"}
        with mock.patch("common.rolling.random.randint", return_value=2):
            answer = self.post("action_roll", roll)
        self.assertEqual(answer.status_code, 200)
        self.assertFalse(Pairing.objects.exists())
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertEqual(self.the_box(bench), "2")
        said = words()
        self.assertEqual(
            answer.json()["said"],
            said.action_panel.row_said.format(
                title=said.action_panel.attack_title, total=2, verdict=said.roll.miss
            ),
        )
        # The page drawn before it is refused, and drawn again.
        stale = self.post("action_roll", roll)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["error"], said.action_panel.moved_on)

    def test_before_the_choices_are_made_no_dice_are_thrown_and_it_says_why(self):
        """The panel stands in its place, gray, and says what to choose
        first; nothing is thrown for it (issue #581)."""
        self.post("workbench_choose", {**self.form(self.bench()), "actor": ""})
        bench = self.bench()
        self.assert_the_action_waits(bench, words().workbench.choose_actor_first)
        self.assertFalse(ActionDue.objects.exists())
        self.assertFalse(RollDue.objects.exists())

    def set_aside(self) -> list[Any]:
        return list(self.expedition.events.filter(kind=KIND_DICE_SET_ASIDE))

    def test_a_page_drawn_changes_nothing_of_dice_held_the_old_way(self):
        self.held_the_old_way()
        before = (Pairing.objects.values().get(), self.kinds())
        self.assertEqual(self.client.get(self.url("dashboard")).status_code, 200)
        self.assertEqual((Pairing.objects.values().get(), self.kinds()), before)
        # Nothing on it is locked by them: every choice, and the action's dice.
        bench = self.bench()
        self.assertIn('<select name="actor"', bench)
        self.assertEqual(self.why_no_accept(bench), "")

    def test_undo_lets_them_go_first_and_then_undoes(self):
        """The Defend they had set up goes back with them, and the stance the
        line took is let go after it."""
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        self.held_the_old_way()
        offered = self.shown_undo()
        self.assertEqual(self.post("undo", {"sequence": offered}).status_code, 200)
        self.assertEqual(len(self.set_aside()), 1)
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.filter(table_state__defending=True).exists())

    def test_the_first_press_lets_them_go_and_says_so_typed_or_rolled(self):
        """Whichever press of the fight's it is, taken or refused."""
        for name, given in (
            ("workbench_choose", {"modifier": "1"}),
            ("workbench_next_actor", {}),
            ("action_throw", {}),
            ("next_turn", {"turn": "nothing the page shows"}),
        ):
            for faces in (None, [20]):
                with self.subTest(name=name, faces=faces):
                    form = self.form(self.chosen())
                    self.held_the_old_way()
                    Pairing.objects.update(held_faces=[faces])
                    before = len(self.set_aside())
                    self.post(name, {**form, **given})
                    self.assertFalse(Pairing.objects.exists())
                    lines = self.set_aside()
                    self.assertEqual(len(lines), before + 1)
                    self.assertEqual(
                        lines[-1].message,
                        words().log.dice_set_aside.format(
                            attacker=self.wolf.display_name, target="Kael", totals=20
                        ),
                    )
                    self.assertEqual(lines[-1].payload["rolled"], [20])

    def test_parting_two_who_hold_them_hands_back_the_set_up_first(self):
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.held_the_old_way()
        pairing = Pairing.objects.get()
        answer = self.client.post(self.url("unpair", pairing.pk))
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(len(self.set_aside()), 1)
        self.assertFalse(Pairing.objects.exists())

    def test_a_press_with_none_held_writes_nothing_of_it(self):
        self.post("workbench_choose", self.form(self.chosen()))
        self.assertEqual(self.set_aside(), [])

    def test_what_was_set_up_to_hold_them_is_handed_back_and_what_moved_is_said(self):
        self.held_the_old_way()
        Pairing.objects.update(modifier=3)
        combat.let_go_of_old_dice(self.expedition.pk, self.game_master)
        pairing, line = Pairing.objects.get(), self.set_aside()[0]
        self.assertEqual((pairing.stated, pairing.held_setup), ([], {}))
        self.assertEqual(
            line.lines,
            combat.left_as_is_said(
                self.wolf.display_name, "Kael", stance_kept=False, pairing_kept=True
            ),
        )

    def test_an_expedition_ended_meanwhile_refuses_the_press_in_words(self):
        """Not as an error of the site's."""
        self.held_the_old_way()
        form = self.form(self.bench())
        type(self.expedition).objects.update(ended_at=timezone.now())
        answer = self.post("workbench_choose", form)
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["error"], words().refusals.ended)

    def test_a_player_lets_nothing_go(self):
        self.held_the_old_way()
        with self.assertRaises(PermissionDenied):
            combat.let_go_of_old_dice(self.expedition.pk, self.player)
        self.assertTrue(Pairing.objects.exclude(stated=[]).exists())
