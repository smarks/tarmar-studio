"""Dice held on the combat workbench (tarmar-studio #427, slice 3a).

The first die held, rolled or typed, commits what was chosen: the pairing,
its facts, the target's response as their stance. These tests hold the
commit to what the page read, the dice to the option and response they were
thrown for, and letting go (Start over, Next turn) to handing back what the
commit made.
"""

import re
from dataclasses import asdict
from html import unescape
from typing import Any

from django.utils.html import escape

from characters.models import Character
from expeditions import combat, due, workbench
from expeditions.dice import DieOwed, HeldDice, HeldDie, Owed, StatedDice, held_dice
from expeditions.models import (
    ARC_FRONT,
    KIND_DICE_LET_GO,
    KIND_DICE_SET_ASIDE,
    KIND_TURN,
    Pairing,
    RollDue,
    Seat,
)
from expeditions.seating import DEFENDING, DODGING, PRONE, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.table import play
from expeditions.wording import words

from .helpers import (
    accept_form,
    bench_as_shown,
    hold_total,
    pair,
    response_wanted,
    roll_and_hold,
    set_facts,
    state_on_the_workbench,
)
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
        self.assertEqual(read.dice_why_not, "")
        return letter

    def shown(self) -> tuple[str, int, str]:
        """The draft, the dice held and the roll asked for, as a page would
        send them."""
        read = self.read()
        assert read.exchange is not None
        return read.mark, len(read.exchange.stated), read.exchange.asked_mark

    def state(self, total: Any) -> workbench.WorkbenchReading:
        seen, held, asked = self.shown()
        return hold_total(
            self.expedition.pk, self.game_master, seen, total, held, asked
        )

    def roll(self, roller: Named) -> workbench.WorkbenchReading:
        """Every die still owed rolled and held, the action not written."""
        return roll_and_hold(self.expedition, self.game_master, roller)

    def hit(self) -> int:
        """A face of the d20 that hits, short of the natural 20's confirm."""
        read = self.read()
        assert read.exchange is not None and read.exchange.face is not None
        self.assertLess(read.exchange.face, 20)
        return read.exchange.face

    def pairing(self) -> Pairing:
        """The wolf's pairing against Kael."""
        return Pairing.objects.get(attacker__figure=self.wolf, target__member=self.kael)

    def start_over(self) -> bool:
        pairing = self.pairing()
        return combat.start_over(
            self.expedition.pk,
            self.game_master,
            pairing.pk,
            combat.stated_mark(pairing.stated),
        )

    def held_by_another(self, pairing: Pairing, total: int) -> object:
        """Hold a die for a pairing from another Game Master's workbench,
        which this one's draft does not hold: dice held at the table that
        this Game Master's choices meet."""
        return state_on_the_workbench(
            self.expedition.pk,
            self.create_dm(username="another-gm"),
            pairing.pk,
            total,
        )

    def kael_stance(self) -> tuple[bool, bool]:
        figure = seated(Seat.objects.get(member=self.kael), combat.ATTACKER_ID)
        return figure.defending, figure.dodging


class TheCommitTest(HeldDiceTestCase):
    def test_the_first_die_commits_the_choices_and_is_not_stale(self):
        """A target never seated, whose response becomes their stance: the
        dice are thrown against the table the commit made."""
        letter = self.chosen(DEFENDING)
        self.assertFalse(Seat.objects.exists())
        kinds = self.kinds()
        read = self.state(self.hit())
        pairing = self.pairing()
        self.assertEqual(pairing.stated, [self.hit_face()])
        self.assertEqual(pairing.held_letter, letter)
        self.assertEqual(pairing.held_response, DEFENDING)
        self.assertEqual(pairing.held_faces, [None])
        self.assertTrue(pairing.held_setup[combat.SETUP_MADE])
        self.assertEqual(
            sorted(pairing.held_setup[combat.SETUP_SEATS]),
            sorted(Seat.objects.values_list("pk", flat=True)),
        )
        self.assertEqual(self.kael_stance(), (True, False))
        # Nothing is written to the log, and the dice read as good.
        self.assertEqual(self.kinds(), kinds)
        assert read.exchange is not None
        self.assertEqual(read.exchange.stated_note, "")
        self.assertEqual(read.exchange.stated, (self.hit_face(),))
        self.assertIsNotNone(read.exchange.owed)
        self.assertEqual(read.dice_why_not, "")
        self.assertTrue(read.held)

    def hit_face(self) -> int:
        return self.pairing().stated[0]

    def test_while_dice_are_held_the_choices_are_locked(self):
        letter = self.chosen()
        read = self.state(self.hit())
        for change in (
            {"actor": self.mira_ref},
            {"actor": self.wolf_ref, "target": self.mira_ref},
            {"actor": self.wolf_ref, "target": self.kael_ref, "letter": "?"},
            {
                "actor": self.wolf_ref,
                "target": self.kael_ref,
                "letter": letter,
                "response": DODGING,
            },
        ):
            with (
                self.subTest(change=change),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.choose(**change)
            self.assertEqual(str(refused.exception), read.held)
        # Next actor is left out for the same reason, and refused with it.
        self.assertEqual(read.next_actor_why_not, read.held)
        with self.assertRaises(ExpeditionRefusal) as refused:
            workbench.next_actor(self.expedition.pk, self.game_master, read.mark)
        self.assertEqual(str(refused.exception), read.held)

    def test_a_fighter_fallen_since_the_dice_were_held_keeps_the_pair_locked(self):
        """The reading and the services agree: the pair the dice are held
        for stays chosen and locked though the target has died, or the
        actor has dropped, since; the dice say they are stale, and Start
        over lets them go."""
        for fallen, fall in (
            ("target", lambda: self.kael_dies()),
            ("actor", lambda: self.wolf_drops()),
        ):
            with self.subTest(fallen=fallen):
                letter = self.chosen()
                self.state(self.hit())
                fall()
                read = self.read()
                self.assertEqual(
                    read.held,
                    words().workbench.dice_held.format(
                        actor=self.wolf.display_name, target="Kael"
                    ),
                )
                self.assertEqual(
                    (read.actor, read.target), (self.wolf_ref, self.kael_ref)
                )
                self.assertEqual(read.next_actor_why_not, read.held)
                assert read.exchange is not None
                self.assertEqual(read.exchange.stated, tuple(self.pairing().stated))
                self.assertEqual(read.dice_why_not, combat.stale_words())
                for change in (
                    {"actor": self.mira_ref},
                    {"actor": self.wolf_ref, "target": self.mira_ref},
                    {"actor": self.wolf_ref, "target": self.kael_ref, "letter": letter},
                ):
                    with self.assertRaises(ExpeditionRefusal) as refused:
                        self.choose(**change)
                    self.assertEqual(str(refused.exception), read.held)
                with self.assertRaises(ExpeditionRefusal) as refused:
                    workbench.next_actor(
                        self.expedition.pk, self.game_master, read.mark
                    )
                self.assertEqual(str(refused.exception), read.held)
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.state(4)
                self.assertEqual(str(refused.exception), read.dice_why_not)
                self.assertTrue(self.start_over())
                read = self.read()
                self.assertEqual(read.held, "")
                # Let go, the fallen fighter reads as not chosen.
                self.assertEqual(read.target if fallen == "target" else read.actor, "")
                self.revive()

    def kael_dies(self) -> None:
        Character.objects.filter(pk=self.kael.pk).update(
            is_alive=False, death_cause="a fall"
        )

    def wolf_drops(self) -> None:
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])

    def revive(self) -> None:
        Character.objects.filter(pk=self.kael.pk).update(is_alive=True, death_cause="")
        self.wolf.fatigue_damage = 0
        self.wolf.save(update_fields=["fatigue_damage"])

    def test_a_die_for_a_roll_the_page_did_not_show_is_refused(self):
        self.chosen()
        seen, held, _asked = self.shown()
        for wrong_held, wrong_asked in ((1, None), (0, "1d6/damage")):
            with (
                self.subTest(held=wrong_held, asked=wrong_asked),
                self.assertRaises(MovedOn),
            ):
                hold_total(
                    self.expedition.pk,
                    self.game_master,
                    seen,
                    10,
                    wrong_held,
                    wrong_asked if wrong_asked is not None else self.shown()[2],
                )
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())

    def test_a_total_the_dice_cannot_show_is_refused_and_nothing_committed(self):
        self.chosen(DEFENDING)
        for total in (0, 21, "5", True):
            page, _showing = bench_as_shown(self.expedition, self.game_master)
            with self.subTest(total=total), self.assertRaises(ExpeditionRefusal):
                due.accept(self.expedition.pk, self.game_master, page, total)
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())

    def test_no_die_is_taken_before_the_response_is_chosen(self):
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref)
        letter = self.the_attack(read).letter
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref, letter=letter)
        self.assertEqual(read.dice_why_not, response_wanted("Kael", DEFENDING))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.state(10)
        self.assertEqual(str(refused.exception), read.dice_why_not)


class RolledDiceTest(HeldDiceTestCase):
    def test_rolled_dice_are_held_with_their_faces_and_nothing_written(self):
        self.chosen()
        kinds = self.kinds()
        hit = self.hit()
        read = self.roll(Named((hit,), (3,)))
        pairing = self.pairing()
        self.assertEqual(pairing.held_faces[0], [hit])
        self.assertEqual(len(pairing.stated), len(pairing.held_faces))
        for total, faces in zip(pairing.stated, pairing.held_faces, strict=True):
            self.assertEqual(total, sum(faces))
        self.assertEqual(self.kinds(), kinds)
        self.assertEqual(read.dice_why_not, words().workbench.every_die_in)
        assert read.exchange is not None
        self.assertTrue(read.exchange.complete)
        self.assertEqual(read.exchange.stated_note, "")

    def test_a_half_stated_blow_is_finished_on_the_site_s_dice(self):
        self.chosen()
        hit = self.hit()
        self.state(hit)
        read = self.roll(Named((4,)))
        pairing = self.pairing()
        self.assertEqual(pairing.stated[0], hit)
        self.assertIsNone(pairing.held_faces[0])
        self.assertTrue(all(face == 4 for face in pairing.held_faces[1]))
        self.assertEqual(read.dice_why_not, words().workbench.every_die_in)

    def test_rolled_faces_and_a_stated_total_play_the_same(self):
        """A die the site rolled and the same total typed in leave the two
        figures the same."""
        self.chosen()
        hit = self.hit()
        self.roll(Named((hit,), (3,)))
        pairing = self.pairing()
        held = held_dice(pairing.stated, pairing.held_faces)
        after = []
        for dice in (HeldDice(held), StatedDice([die.total for die in held])):
            attacker = seated(pairing.attacker, combat.ATTACKER_ID)
            target = seated(pairing.target, combat.TARGET_ID)
            laid = combat.lay_pairing(pairing, attacker, target)
            option = next(
                one
                for one in combat.menu_for(laid, attacker)
                if one.letter == pairing.held_letter
            )
            play(laid.state, attacker, option, dice, modifier=pairing.modifier)
            after.append((asdict(attacker), asdict(target)))
        self.assertEqual(after[0], after[1])

    def test_start_over_says_the_rolled_dice_set_aside(self):
        self.chosen()
        hit = self.hit()
        self.roll(Named((hit,), (3,)))
        totals = self.pairing().stated
        self.assertTrue(self.start_over())
        line = self.expedition.events.get(kind=KIND_DICE_SET_ASIDE)
        self.assertEqual(
            line.message,
            words().log.dice_set_aside.format(
                attacker=self.wolf.display_name,
                target="Kael",
                totals=words().log.dice_set_aside_joiner.join(map(str, totals)),
            ),
        )
        self.assertFalse(line.undoable)

    def test_typed_dice_let_go_write_no_line(self):
        self.chosen()
        self.state(self.hit())
        kinds = self.kinds()
        self.assertTrue(self.start_over())
        self.assertEqual(self.kinds(), kinds)


class HandingBackTest(HeldDiceTestCase):
    def test_start_over_hands_back_the_pairing_the_seats_and_the_stance(self):
        self.chosen(DEFENDING)
        self.state(self.hit())
        self.assertTrue(self.start_over())
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())
        read = self.read()
        self.assertEqual(read.held, "")
        self.assertEqual(read.response, DEFENDING)
        self.assertEqual(read.dice_why_not, "")

    def test_a_seat_another_tab_paired_since_is_kept(self):
        self.chosen()
        self.state(self.hit())
        pair(self.expedition.pk, self.mira_ref, self.wolf_ref)
        self.assertTrue(self.start_over())
        (left,) = Pairing.objects.all()
        self.assertEqual(left.attacker.member, self.mira)
        self.assertTrue(Seat.objects.filter(figure=self.wolf).exists())
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())

    def left_table(self) -> str:
        return words().log.undo_left_table.format(name="Kael")

    def dodge(self) -> None:
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DODGING, True
        )

    def test_a_stance_changed_since_is_left_as_it_is_and_said(self):
        """Dice typed in, let go: a line of their own says what was left,
        as Undo says it."""
        self.chosen(DEFENDING)
        self.state(self.hit())
        self.dodge()
        self.assertTrue(self.start_over())
        self.assertEqual(self.kael_stance(), (False, True))
        line = self.expedition.events.get(kind=KIND_DICE_LET_GO)
        self.assertEqual(
            line.message,
            words().log.dice_let_go.format(
                attacker=self.wolf.display_name, target="Kael"
            ),
        )
        self.assertEqual(line.lines, [self.left_table()])

    def test_a_stance_held_before_the_response_is_put_back(self):
        """Kael dodging already, Defend chosen as his response: Start over
        gives him his Dodge back, not no stance at all."""
        self.dodge()
        self.chosen(DEFENDING)
        self.state(self.hit())
        self.assertEqual(self.kael_stance(), (True, False))
        self.assertTrue(self.start_over())
        self.assertEqual(self.kael_stance(), (False, True))
        self.assertFalse(self.expedition.events.filter(kind=KIND_DICE_LET_GO).exists())

    def test_rolled_dice_set_aside_say_what_was_left_under_their_line(self):
        self.chosen(DEFENDING)
        self.roll(Named((self.hit(),), (3,)))
        self.dodge()
        self.assertTrue(self.start_over())
        self.assertFalse(self.expedition.events.filter(kind=KIND_DICE_LET_GO))
        line = self.expedition.events.get(kind=KIND_DICE_SET_ASIDE)
        self.assertEqual(line.lines, [self.left_table()])

    def test_a_pairing_changed_since_is_left_and_said(self):
        """No service changes a pairing's facts while it holds dice; one
        changed all the same is left at the table, and said."""
        self.chosen()
        self.state(self.hit())
        Pairing.objects.filter(pk=self.pairing().pk).update(modifier=5)
        self.assertTrue(self.start_over())
        self.assertEqual(self.pairing().modifier, 5)
        line = self.expedition.events.get(kind=KIND_DICE_LET_GO)
        self.assertEqual(
            line.lines,
            [
                words().log.undo_pairing_left.format(
                    attacker=self.wolf.display_name, target="Kael"
                )
            ],
        )

    def test_a_prone_taken_over_held_dice_s_defend_is_no_action_once_let_go(self):
        """Dice held with Kael's Defend as the response, then Prone taken by
        hand: its line records the Defend held, which it did not take. Start
        over lets the Defend go, and Kael has not acted."""
        self.chosen(DEFENDING)
        self.state(self.hit())
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, PRONE, True
        )
        self.assertTrue(self.start_over())
        self.assertEqual(self.kael_stance(), (False, False))
        self.choose(actor=self.kael_ref)
        self.assertEqual(self.read().actor_acted, "")

    def test_only_what_the_commit_set_is_compared_and_handed_back(self):
        """The stance the commit took (Defend) is handed back though the
        rest of Kael's table state has changed since; the rest stays."""
        self.chosen(DEFENDING)
        self.state(self.hit())
        seat = Seat.objects.get(member=self.kael)
        seat.table_state = {**seat.table_state, PRONE: True}
        seat.save(update_fields=["table_state"])
        self.assertTrue(self.start_over())
        self.assertEqual(Seat.objects.get(pk=seat.pk).table_state, {PRONE: True})
        self.assertFalse(self.expedition.events.filter(kind=KIND_DICE_LET_GO))

    def test_a_pairing_there_before_keeps_itself_and_gets_its_facts_back(self):
        made = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        set_facts(
            made.pk,
            arc=made.arc,
            range_hexes="",
            modifier=2,
        )
        letter = self.chosen()
        read = self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
            modifier="-1",
        )
        self.assertEqual(read.modifier, -1)
        self.state(self.hit())
        self.assertEqual(self.pairing().modifier, -1)
        self.assertFalse(self.pairing().held_setup[combat.SETUP_MADE])
        self.assertTrue(self.start_over())
        self.assertEqual(self.pairing().pk, made.pk)
        self.assertEqual(self.pairing().modifier, 2)

    def test_next_turn_lets_held_dice_go_and_hands_back_what_they_made(self):
        self.chosen(DEFENDING)
        self.state(self.hit())
        line = self.next_turn()
        self.assertEqual(line.kind, KIND_TURN)
        self.assertFalse(Pairing.objects.exists())
        self.assertIn(
            words().log.dice_let_go.format(
                attacker=self.wolf.display_name, target="Kael"
            ),
            line.lines,
        )
        self.assertEqual(self.read().held, "")

    def test_next_turn_says_what_it_left_under_the_dice_let_go(self):
        self.chosen(DEFENDING)
        self.state(self.hit())
        self.dodge()
        line = self.next_turn()
        let_go = words().log.dice_let_go.format(
            attacker=self.wolf.display_name, target="Kael"
        )
        index = line.lines.index(let_go)
        self.assertEqual(line.lines[index + 1], self.left_table())


class HeldDiceReadTest(HeldDiceTestCase):
    def test_faces_from_another_release_read_as_stated(self):
        """A release that predates the faces writes totals alone, and may let
        dice go without clearing the faces: what does not fit reads as a
        total stated at the table."""
        for stated, faces, expected in (
            ([7, 4], [], [HeldDie(7), HeldDie(4)]),
            ([7], [[3, 4], [1]], [HeldDie(7, (3, 4))]),
            ([9], [[3, 4]], [HeldDie(9)]),
            ([9], ["x"], [HeldDie(9)]),
            ([2, 9], [None, [4, 5]], [HeldDie(2), HeldDie(9, (4, 5))]),
        ):
            with self.subTest(stated=stated, faces=faces):
                self.assertEqual(held_dice(stated, faces), expected)

    def test_a_die_with_no_count_of_roll_was_taken_as_first_thrown(self):
        """The release before held dice and counted nothing."""
        for counted, expected in (([], [0, 0]), ([3], [3, 0]), ([1, 2, 5], [1, 2])):
            with self.subTest(counted=counted):
                dice = held_dice([7, 4], [], counted)
                self.assertEqual([die.rolled_again for die in dice], expected)


class ReverseAndStaleTest(HeldDiceTestCase):
    def test_no_die_is_taken_while_the_range_would_move_under_reverse_dice(self):
        """Kael's shot at the wolf from six hexes holds a die; the wolf's
        blow hand to hand would give that pairing another distance. The
        range says why it is off, and a range sent is refused with the same
        words, committing nothing."""
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": "longbow", "quantity": 1}]
        )
        reverse = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        reverse = set_facts(
            reverse.pk,
            arc=reverse.arc,
            range_hexes=6,
            modifier=0,
        )
        row = combat.read_exchange(Pairing.objects.get(pk=reverse.pk))
        assert row.owed is not None and row.face is not None
        held = self.held_by_another(reverse, row.face)
        # A hit: the damage is owed, and the die is held.
        self.assertIsInstance(held, Owed)
        reverse.refresh_from_db()
        self.assertEqual(reverse.stated, [row.face])
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref)
        # The pair takes the reverse's range, which the dice there were
        # thrown against: the range is off, saying why, and a range sent all
        # the same is refused in those words.
        self.assertEqual(read.range_hexes, 6)
        locked = words().refusals.reverse_facts_locked.format(
            attacker="Kael", target=self.wolf.display_name
        )
        self.assertEqual(read.range_why_not, locked)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.choose(actor=self.wolf_ref, target=self.kael_ref, range="")
        self.assertEqual(str(refused.exception), locked)
        self.assertEqual(self.read().range_hexes, 6)
        self.assertFalse(Pairing.objects.filter(attacker__figure=self.wolf).exists())
        reverse.refresh_from_db()
        self.assertEqual((reverse.range_hexes, reverse.stated), (6, [row.face]))

    def test_while_dice_are_held_the_facts_shown_are_the_pairing_s(self):
        """Dice held from another workbench for the pair the draft names:
        the locked arc, range and modifier read as the pairing holds them,
        not as the draft does."""
        made = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        made = set_facts(
            made.pk,
            arc=made.arc,
            range_hexes="",
            modifier=2,
        )
        letter = self.chosen()
        read = self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
            modifier="-1",
        )
        self.assertEqual(read.modifier, -1)
        row = combat.read_exchange(self.pairing())
        assert row.owed is not None and row.face is not None
        self.held_by_another(made, row.face)
        read = self.read()
        self.assertTrue(read.held)
        self.assertEqual(self.draft().modifier, -1)
        self.assertEqual(
            (read.arc, read.range_hexes, read.modifier), (made.arc, None, 2)
        )

    def test_the_range_moved_on_the_reverse_pairing_is_handed_back(self):
        reverse = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        set_facts(
            reverse.pk,
            arc=reverse.arc,
            range_hexes=3,
            modifier=0,
        )
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref)
        # The pair took the reverse's range; hand to hand is chosen instead.
        self.assertEqual(read.range_hexes, 3)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref, range="")
        letter = self.the_attack(read).letter
        self.choose(actor=self.wolf_ref, target=self.kael_ref, letter=letter)
        read = self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        self.assertIsNone(read.range_hexes)
        self.state(self.hit())
        reverse.refresh_from_db()
        self.assertIsNone(reverse.range_hexes)
        self.assertTrue(self.start_over())
        reverse.refresh_from_db()
        self.assertEqual(reverse.range_hexes, 3)

    def test_dice_the_table_moved_under_say_so_and_take_no_more(self):
        self.chosen()
        self.state(self.hit())
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        read = self.read()
        assert read.exchange is not None
        self.assertTrue(read.exchange.stated_note)
        self.assertEqual(read.dice_why_not, read.exchange.stated_note)
        with self.assertRaises(ExpeditionRefusal):
            self.state(4)

    def test_an_option_aimed_at_nobody_rolls_nothing_here(self):
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=workbench.NOBODY)
        self.assertEqual(read.dice_why_not, words().workbench.choose_option_first)
        letter = next(one.letter for one in read.options if not one.why_not)
        read = self.choose(actor=self.wolf_ref, target=workbench.NOBODY, letter=letter)
        # No die is thrown here for it; Resolve takes it at once.
        self.assertEqual(read.dice_why_not, words().workbench.rolls_no_dice)
        self.assertEqual(read.resolve_why_not, "")


class HeldDiceAnswerTest(HeldDiceTestCase):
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


class HeldDicePanelTestCase(WorkbenchPanelTestCase):
    def chosen(self) -> str:
        """The wolf's attack on Kael chosen, no response; the bench drawn."""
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
        return self.bench()


class HeldDicePanelTest(HeldDicePanelTestCase):
    def test_the_actor_felled_the_page_says_only_why_and_to_start_over(self):
        self.chosen()
        self.post(
            "workbench_state", {**form_fields(accept_form(self.bench())), "total": "20"}
        )
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        bench = self.bench()
        said = words().workbench
        self.assertIn('id="expedition-workbench-held"', bench)
        self.assertIn('id="expedition-workbench-start-over"', bench)
        down = words().combat_panel.is_down.format(name=self.wolf.display_name)
        self.assertIn(
            f'id="expedition-workbench-options-why-not">{escape(down)}</p>', bench
        )
        for unhelpful in (said.choose_option_first, said.options_none):
            self.assertNotIn(escape(unhelpful), bench)
        self.assertNotIn("expedition-workbench-responses-why-not", bench)

    def setUp(self):
        """The turn's initiative in: the workbench's is the one roll due."""
        super().setUp()
        self.roll_initiative_as_shown()

    def test_a_die_typed_on_the_page_is_held_and_start_over_lets_it_go(self):
        bench = self.chosen()
        state = accept_form(bench)
        face = re.search(r'id="expedition-workbench-line" data-face="(\d+)"', bench)
        assert face is not None
        answer = self.post(
            "workbench_state", {**form_fields(state), "total": face.group(1)}
        )
        self.assertEqual(answer.status_code, 200)
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertIn('id="expedition-workbench-held"', bench)
        # Every choice the dice were thrown for is in words, none of them a
        # control that would be refused (#582); the one not taken leaves its
        # room and nothing to read.
        choices = found(
            r'<form[^>]*id="expedition-workbench-form".*?</form>',
            bench,
        )
        self.assertNotRegex(choices, r'<(select|button|input (?!type="hidden"))')
        chosen = re.findall(
            r'<strong class="expedition-chosen-value">(.*?)</strong>', choices
        )
        arcs = dict(combat.arc_choices())
        self.expedition.refresh_from_db()
        read = workbench.reading(self.expedition, self.game_master)
        actor = next(choice for choice in read.actors if choice.chosen)
        self.assertEqual(actor.ref, self.wolf_ref)
        self.assertEqual(
            [unescape(value) for value in chosen],
            [
                actor.words,
                "Kael",
                arcs[ARC_FRONT],
                words().combat_panel.range_none,
                "0",
            ],
        )
        self.assertEqual(choices.count("data-option-held="), 1)
        self.assertEqual(
            re.findall(r'data-response-held="([^"]*)"', choices),
            [workbench.RESPONSE_NONE],
        )
        # Next actor would be refused while the dice are held: it is not
        # drawn, and why the choices are locked is said over them.
        self.assertNotIn('id="expedition-workbench-next-actor"', bench)
        held = escape(
            words().workbench.dice_held.format(
                actor=self.wolf.display_name, target="Kael"
            )
        )
        self.assertIn(f'id="expedition-workbench-held">{held}<', bench)
        start_over = found(
            r'<form[^>]*>(?:(?!</form>).)*id="expedition-workbench-start-over".*?</form>',
            bench,
        )
        action = re.search(r'action="([^"]+)"', start_over)
        assert action is not None
        answer = self.post_json(action.group(1), form_fields(start_over))
        self.assertEqual(answer.status_code, 200)
        self.assertFalse(Pairing.objects.exists())
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertNotIn('id="expedition-workbench-held"', bench)

    def test_roll_from_the_page_throws_again_and_holds_nothing(self):
        bench = self.chosen()
        before = RollDue.objects.get()
        roll = found(r'<form[^>]*action="[^"]*/workbench/roll/".*?</form>', bench)
        answer = self.post("workbench_roll", form_fields(roll))
        self.assertEqual(answer.status_code, 200)
        after = RollDue.objects.get()
        self.assertEqual((after.pk, after.times_rolled), (before.pk, 2))
        self.assertFalse(Pairing.objects.exists())
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertNotIn('id="expedition-workbench-held-dice"', bench)
        self.assertEqual(
            form_fields(accept_form(bench))["total"], str(sum(after.faces))
        )
        self.assertEqual(
            answer.json()["said"],
            words().roll.thrown_again.format(total=sum(after.faces)),
        )
        # The page drawn before it is refused, and drawn again.
        stale = self.post("workbench_roll", form_fields(roll))
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["error"], words().roll.moved_on)

    def test_before_the_choices_are_made_no_roll_is_asked_for_and_it_says_why(self):
        """The roll an attack begins with stands in its place, off, and says
        what to choose first; nothing is thrown for it (issue #581)."""
        self.post("workbench_choose", {**self.form(self.bench()), "actor": ""})
        bench = self.bench()
        self.assert_the_roll_waits(bench, words().workbench.choose_actor_first)
        self.assertFalse(RollDue.objects.exists())
