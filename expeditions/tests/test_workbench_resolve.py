"""Resolving on the combat workbench (tarmar-studio #427, slice 3b).

With every die held, the workbench shows what the dice would do before
anything is written; Resolve writes it, die by die as the dice were held,
or with none held commits the choices and rolls every die in one press. The
line carries what the workbench set up to hold the first die, and its undo
hands it back. With Nobody the target, the actor's own action (Defend,
Sheathe, Pick up) is taken with no die and no pairing, through the same
resolving.
"""

import re
from unittest import mock

from django.utils.html import escape

from characters import services as character_services
from characters.models import Character
from expeditions import combat, damage_set, falls, resolve, services, undo, workbench
from expeditions.dice import DieOwed, HeldDice, HeldDie, held_dice
from expeditions.events import record_event
from expeditions.log_entries import entry_of
from expeditions.models import (
    KIND_ACT_AGAIN,
    KIND_ACTION,
    KIND_INITIATIVE_ROLLED,
    KIND_STANCE,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.resolve import PAYLOAD_SETUP, ROLL_STATED, ROLLS
from expeditions.seating import DEFENDING, DODGING, PRONE, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import pair, set_facts
from .test_encounter_views import found
from .test_held_dice import HeldDicePanelTestCase, HeldDiceTestCase
from .test_refine import form_fields
from .test_resolve import Named

#: A face of each damage die the tests roll: one every die has.
DAMAGE_FACE = 3


class ResolveTestCase(HeldDiceTestCase):
    def resolve_now(self, roller: Named | None = None):
        seen, held, asked = self.shown()
        return workbench.resolve_chosen(
            self.expedition.pk, self.game_master, seen, held, asked, roller=roller
        )

    def undo_last(self):
        offered = self.shown_undo()
        assert offered is not None
        return undo.undo(self.expedition.pk, self.game_master, offered)

    def act_again(self):
        """Press the Game Master's "act again" for the actor chosen, as a
        page just drawn would."""
        return workbench.act_again(
            self.expedition.pk, self.game_master, self.read().mark
        )


class TheOutcomeBeforeResolveTest(ResolveTestCase):
    def test_every_die_held_shows_what_resolve_then_writes(self):
        """The outcome shown before Resolve, read on scratch figures, is the
        line Resolve writes and what it takes from each figure."""
        self.chosen(DEFENDING)
        self.roll(Named((self.hit(),), (DAMAGE_FACE,)))
        kinds = self.kinds()
        read = self.read()
        before = read.outcome
        assert before is not None
        self.assertFalse(before.written)
        self.assertTrue(before.entry.details)
        self.assertEqual(read.resolve_why_not, "")
        self.assertEqual(self.kinds(), kinds)
        event = self.resolve_now()
        self.assertEqual(entry_of(event), before.entry)
        after = self.read().outcome
        assert after is not None
        self.assertTrue(after.written)
        self.assertEqual(after.entry, before.entry)
        # The same figures hurt by the same amounts, each said once as what
        # it would take and then as what it took.
        self.assertEqual(len(before.losses), len(after.losses))
        self.assertEqual(
            [re.findall(r"\d+", loss) for loss in before.losses],
            [re.findall(r"\d+", loss) for loss in after.losses],
        )

    def test_partly_held_shows_no_outcome_and_resolve_waits_for_the_die(self):
        self.chosen()
        read = self.state(self.hit())
        self.assertIsNone(read.outcome)
        assert read.exchange is not None and read.exchange.owed is not None
        owed = read.exchange.owed
        self.assertEqual(
            read.resolve_why_not,
            words().workbench.resolve_waits.format(
                dice=owed.dice, purpose=owed.purpose
            ),
        )
        kinds = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_now()
        self.assertEqual(str(refused.exception), read.resolve_why_not)
        self.assertEqual(self.kinds(), kinds)

    def test_before_the_choices_resolve_waits_as_the_dice_do(self):
        read = self.read()
        self.assertEqual(read.resolve_why_not, words().workbench.choose_actor_first)
        self.assertEqual(read.resolve_why_not, read.dice_why_not)
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref)
        letter = self.the_attack(read).letter
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref, letter=letter)
        self.assertEqual(read.resolve_why_not, words().workbench.choose_response_first)
        with self.assertRaises(ExpeditionRefusal):
            self.resolve_now(Named((10,), (DAMAGE_FACE,)))
        self.assertFalse(Pairing.objects.exists())


class ResolveTest(ResolveTestCase):
    def test_rolled_dice_are_written_as_thrown_with_the_setup(self):
        self.chosen(DEFENDING)
        self.roll(Named((self.hit(),), (DAMAGE_FACE,)))
        setup = dict(self.pairing().held_setup)
        event = self.resolve_now()
        self.assertEqual(event.kind, KIND_ACTION)
        self.assertEqual(event.payload[PAYLOAD_SETUP], setup)
        self.assertTrue(event.payload[ROLLS])
        self.assertFalse(any(roll[ROLL_STATED] for roll in event.payload[ROLLS]))
        self.assertFalse(event.message.endswith(words().log.action_stated))
        self.assertTrue(any(f"[{self.hit()}]" in line for line in event.lines))
        # The dice are let go; the engagement and the stance stay until the
        # line is undone.
        pairing = self.pairing()
        self.assertEqual((pairing.stated, pairing.held_setup), ([], {}))
        self.assertEqual(self.kael_stance(), (True, False))
        self.assertEqual(self.read().held, "")

    def test_a_typed_die_and_a_rolled_die_are_each_written_as_they_were(self):
        self.chosen()
        hit = self.hit()
        self.state(hit)
        self.roll(Named((DAMAGE_FACE,)))
        event = self.resolve_now()
        flags = [roll[ROLL_STATED] for roll in event.payload[ROLLS]]
        self.assertEqual(flags[0], True)
        self.assertFalse(any(flags[1:]))
        self.assertTrue(event.message.endswith(words().log.action_stated))
        stated = words().log.stated_faces.format(total=hit)
        self.assertEqual(sum(stated in line for line in event.lines), 1)
        self.assertTrue(any(f"[{DAMAGE_FACE}" in line for line in event.lines))

    def test_with_no_die_held_one_press_commits_and_rolls_every_die(self):
        """A monster's blow by one press: the choices committed and every
        die rolled on the site's roller, the setup in the line."""
        self.chosen(DEFENDING)
        self.assertFalse(Seat.objects.exists())
        read = self.read()
        self.assertEqual(read.resolve_why_not, "")
        dice = Named((self.hit(),), (DAMAGE_FACE,))
        event = self.resolve_now(dice)
        self.assertEqual(dice.waiting, [])
        setup = event.payload[PAYLOAD_SETUP]
        self.assertTrue(setup[combat.SETUP_MADE])
        self.assertEqual(len(setup[combat.SETUP_SEATS]), 2)
        self.assertFalse(any(roll[ROLL_STATED] for roll in event.payload[ROLLS]))
        self.assertEqual(self.pairing().stated, [])
        self.assertEqual(self.kael_stance(), (True, False))

    def test_a_page_that_showed_other_dice_is_refused(self):
        """A page drawn before the dice were rolled in another tab would
        roll them all afresh: it is refused, and nothing is written."""
        self.chosen()
        seen, held, asked = self.shown()
        self.roll(Named((self.hit(),), (DAMAGE_FACE,)))
        for given in ((self.read().mark, held, asked), (seen, held, asked)):
            with self.subTest(given=given), self.assertRaises(MovedOn):
                workbench.resolve_chosen(self.expedition.pk, self.game_master, *given)
        self.assertNotIn(KIND_ACTION, self.kinds())
        self.assertTrue(self.pairing().stated)

    def test_an_attack_no_longer_on_the_menu_is_refused(self):
        """The held option gone from the menu: played on scratch figures,
        the attack is refused in the configured words."""
        self.chosen()
        self.state(self.hit())
        with self.assertRaises(ExpeditionRefusal) as refused:
            combat.play_held(self.pairing(), "?", HeldDice([HeldDie(self.hit())]))
        self.assertEqual(
            str(refused.exception),
            words().refusals.not_on_the_menu.format(
                attacker=self.wolf.display_name, target="Kael"
            ),
        )


class OneReadingOfALetterTest(ResolveTestCase):
    """What a letter means is read once (combat.option_meant): the row's
    line, the workbench's choices and outcome and the resolving agree."""

    def kael_at_the_wolf_saved(self) -> Pairing:
        made = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        return Pairing.objects.get(pk=made.pk)

    def played_at_the_table(self, read: workbench.WorkbenchReading) -> list[str]:
        """The options aimed at the target that the dashboard does not
        resolve: HTH ATTACK and ATTEMPT HTH, for Kael engaged with the
        wolf."""
        assert read.exchange is not None
        aimed = [
            option.letter
            for option in read.exchange.options
            if option.aimed and not option.on_dashboard
        ]
        self.assertTrue(aimed)
        return aimed

    def test_the_attack_priced_is_named_by_the_option_chosen(self):
        pairing = self.kael_at_the_wolf_saved()
        attacker = seated(pairing.attacker, combat.ATTACKER_ID)
        target = seated(pairing.target, combat.TARGET_ID)
        menu = combat.menu_for(combat.lay_pairing(pairing, attacker, target), attacker)
        paired = combat.paired_attack(pairing, menu)
        assert paired is not None
        unchosen = combat.read_exchange(pairing)
        self.assertEqual(
            (unchosen.priced_letter, unchosen.priced_attack),
            (paired.letter, paired.name),
        )
        aimed = [option for option in unchosen.options if option.on_dashboard]
        meant = [
            chosen
            for chosen in (
                combat.option_meant(pairing, menu, option.letter) for option in aimed
            )
            if chosen is not None and chosen.target_id == combat.TARGET_ID
        ]
        self.assertTrue(meant)
        for chosen in meant:
            with self.subTest(letter=chosen.letter):
                read = combat.read_exchange(pairing, letter=chosen.letter)
                self.assertEqual(
                    (read.priced_letter, read.priced_attack),
                    (chosen.letter, chosen.name),
                )

    def test_whether_an_option_is_offered_does_not_depend_on_which_is_chosen(self):
        pairing = self.kael_at_the_wolf_saved()
        offered = {
            option.letter: option.on_dashboard
            for option in combat.read_exchange(pairing).options
        }
        attacker = seated(pairing.attacker, combat.ATTACKER_ID)
        target = seated(pairing.target, combat.TARGET_ID)
        menu = combat.menu_for(combat.lay_pairing(pairing, attacker, target), attacker)
        refused = words().refusals.not_on_the_menu.format(
            attacker="Kael", target=self.wolf.display_name
        )
        for letter, on_dashboard in offered.items():
            with self.subTest(letter=letter):
                read = combat.read_exchange(pairing, letter=letter)
                self.assertEqual(
                    {option.letter: option.on_dashboard for option in read.options},
                    offered,
                )
                meant = combat.option_meant(pairing, menu, letter)
                self.assertEqual(meant is not None, on_dashboard)
                try:
                    combat.play_held(pairing, letter, HeldDice([]))
                    played = True
                except DieOwed:
                    played = True
                except ExpeditionRefusal as refusal:
                    self.assertEqual(str(refusal), refused)
                    played = False
                self.assertEqual(played, on_dashboard)
                if on_dashboard:
                    self.assertIs(resolve._option_for(pairing, menu, letter), meant)
                else:
                    with self.assertRaises(ExpeditionRefusal) as resolving:
                        resolve._option_for(pairing, menu, letter)
                    self.assertEqual(str(resolving.exception), refused)

    def test_an_aimed_option_played_at_the_table_is_refused_before_any_die(self):
        """Chosen through choose(), an aimed option the resolving refuses
        is refused there, in the words beside it; and a draft that holds
        one anyway resolves nothing and commits nothing."""
        read = self.kael_at_the_wolf()
        at_the_table = words().workbench.played_at_the_table
        for letter in self.played_at_the_table(read):
            with self.subTest(letter=letter):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.choose(
                        actor=self.kael_ref, target=self.wolf_ref, letter=letter
                    )
                self.assertEqual(str(refused.exception), at_the_table)
                shown = next(o for o in self.read().options if o.letter == letter)
                self.assertEqual(shown.why_not, at_the_table)
                self.assertFalse(shown.chosen)
                # A draft holding it all the same, as one chosen while the
                # table offered it would.
                draft = self.draft()
                draft.letter, draft.response = letter, workbench.RESPONSE_NONE
                draft.save()
                kinds = self.kinds()
                read = self.read()
                self.assertEqual(read.letter, "")
                self.assertEqual(
                    read.resolve_why_not, words().workbench.choose_option_first
                )
                with self.assertRaises(ExpeditionRefusal) as resolving:
                    self.resolve_now(Named((10,), (DAMAGE_FACE,)))
                self.assertEqual(str(resolving.exception), read.resolve_why_not)
                self.assertEqual(self.kinds(), kinds)
                self.assertFalse(Pairing.objects.exists())
                self.assertFalse(Seat.objects.exists())


class OneActionATurnTest(ResolveTestCase):
    """A figure takes one action a turn: once the actor's line is written,
    Resolve and the dice are off, pointing to Next actor."""

    def acted_words(self) -> str:
        said = words().workbench
        return said.actor_has_acted.format(
            name=self.wolf.display_name, next_actor=said.next_actor_button
        )

    def test_a_page_drawn_before_the_blow_is_refused(self):
        """A second tab's page, drawn before Resolve, would write a second
        blow: its mark holds the actor's action this turn, and is refused."""
        self.chosen()
        stale = self.shown()
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        for press in (
            lambda: workbench.resolve_chosen(
                self.expedition.pk,
                self.game_master,
                *stale,
                roller=Named((self.hit(),), (DAMAGE_FACE,)),
            ),
            lambda: workbench.roll_dice(
                self.expedition.pk,
                self.game_master,
                *stale,
                roller=Named((self.hit(),), (DAMAGE_FACE,)),
            ),
        ):
            with self.subTest(press=press), self.assertRaises(MovedOn):
                press()
        self.assertEqual(self.kinds().count(KIND_ACTION), 1)

    def test_the_page_drawn_after_says_the_actor_has_acted(self):
        self.chosen()
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        read = self.read()
        self.assertEqual(read.resolve_why_not, self.acted_words())
        self.assertEqual(read.dice_why_not, self.acted_words())
        self.assertEqual(read.next_actor_why_not, "")
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertEqual(str(refused.exception), self.acted_words())
        self.assertEqual(self.kinds().count(KIND_ACTION), 1)
        # Undone, the blow was never taken: the actor may act again.
        self.undo_last()
        self.assertEqual(self.read().resolve_why_not, "")

    def test_the_last_who_can_act_is_pointed_to_next_turn(self):
        """With nobody after the actor able to act, Next actor is off; the
        reason points to Next turn instead. Kael acts after the wolf and
        before Mira, who is dead."""
        Character.objects.filter(pk=self.mira.pk).update(
            is_alive=False, death_cause="a fall"
        )
        self.assertEqual(
            [actor.ref for actor in self.read().actors][-2:],
            [self.kael_ref, self.mira_ref],
        )
        read = self.kael_at_the_wolf()
        letter = self.the_attack(read).letter
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter)
        read = self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        assert read.actor_box is not None
        name = read.actor_box.card.name
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        read = self.read()
        self.assertEqual(read.next_actor_why_not, words().workbench.next_actor_none)
        self.assertEqual(
            read.resolve_why_not,
            words().workbench.actor_has_acted_last.format(
                name=name, next_turn=words().combat_panel.next_turn_button
            ),
        )


class AResponseIsTheDefendersActionTest(ResolveTestCase):
    """Defend or Dodge given as the workbench's response is the defender's
    action for the turn, as Defend taken by hand is: the blow's line holds
    it, in what the workbench set up."""

    def kael_strikes_the_wolf(self, response: str):
        """Kael's blow at the wolf, who answers as given; for Dodge, which
        the wolf may take only out of hand-to-hand, a longbow shot from six
        hexes."""
        facts: dict[str, str] = {}
        if response == DODGING:
            Character.objects.filter(pk=self.kael.pk).update(
                equipment=[{"item_id": "longbow", "quantity": 1}]
            )
            facts = {"range": "6"}
        self.kael_at_the_wolf()
        read = self.choose(actor=self.kael_ref, target=self.wolf_ref, **facts)
        letter = self.the_attack(read).letter
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter, **facts)
        read = self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=letter,
            response=response,
            **facts,
        )
        self.assertEqual(read.response, response)
        assert read.exchange is not None and read.exchange.face is not None
        self.assertGreater(read.exchange.face, 2)
        # A plain miss: the one die is every die, and the wolf stands.
        return self.resolve_now(Named((2,)))

    def mira_at_the_wolf(self) -> workbench.WorkbenchReading:
        self.choose(actor=self.mira_ref)
        read = self.choose(actor=self.mira_ref, target=self.wolf_ref)
        letter = self.the_attack(read).letter
        return self.choose(actor=self.mira_ref, target=self.wolf_ref, letter=letter)

    def test_the_defender_has_acted_and_another_attacker_is_told(self):
        said = words().workbench
        for response in (DEFENDING, DODGING):
            with self.subTest(response=response):
                event = self.kael_strikes_the_wolf(response)
                _, left = event.payload[PAYLOAD_SETUP][combat.SETUP_STANCE]
                self.assertTrue(left.get(response))
                self.choose(actor=self.wolf_ref)
                read = self.read()
                self.assertEqual(
                    read.actor_acted,
                    said.actor_has_acted.format(
                        name=self.wolf.display_name,
                        next_actor=said.next_actor_button,
                    ),
                )
                self.assertEqual(read.dice_why_not, read.actor_acted)
                read = self.mira_at_the_wolf()
                self.assertEqual(
                    read.order_note,
                    said.target_has_acted.format(name=self.wolf.display_name),
                )
                # Undone, neither the blow nor the response was ever taken.
                self.undo_last()
                read = self.read()
                self.assertEqual(read.order_note, "")
                self.choose(actor=self.wolf_ref)
                self.assertEqual(self.read().actor_acted, "")

    def test_a_stance_taken_by_hand_over_a_response_s_defend_is_no_action(self):
        """A Prone taken by hand while the response's Defend is held records
        the Defend in its table state; it did not take it, so undoing the
        blow gives the action back."""
        self.kael_strikes_the_wolf(DEFENDING)
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, PRONE, True
        )
        self.undo_last()
        self.choose(actor=self.wolf_ref)
        self.assertEqual(self.read().actor_acted, "")

    def test_a_stance_line_from_before_its_change_was_written_is_read_back(self):
        """A stance line written before it said which stance it changed is
        read by what it holds: Defend or Dodge counts, though the line may
        have taken only a Prone; the next turn clears it."""
        wolf = pair(self.expedition.pk, self.kael_ref, self.wolf_ref).target

        def older_line(table_state):
            record_event(
                self.expedition,
                KIND_STANCE,
                actor=self.game_master,
                payload={
                    combat.STANCE_SEAT: self.wolf_ref,
                    combat.STANCE_TABLE_STATE: table_state,
                },
                name=wolf.figure.display_name,
                stance="",
            )

        def acted() -> bool:
            self.choose(actor=self.wolf_ref)
            return bool(self.read().actor_acted)

        older_line({PRONE: True})
        self.assertFalse(acted())
        # A Prone line that recorded a Defend held: read as the action.
        older_line({PRONE: True, DEFENDING: True})
        self.assertTrue(acted())
        self.next_turn()
        self.assertFalse(acted())
        older_line({DODGING: True})
        self.assertTrue(acted())

    def test_a_response_that_lets_a_stance_go_is_no_action(self):
        """A response of none, given to a wolf whose seat holds a Defend
        from no line this turn, writes a stance with neither Defend nor
        Dodge: it is no action."""
        made = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        Seat.objects.filter(pk=made.target_id).update(table_state={DEFENDING: True})
        read = self.kael_at_the_wolf()
        letter = self.the_attack(read).letter
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter)
        self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        event = self.resolve_now(Named((2,)))
        before, left = event.payload[PAYLOAD_SETUP][combat.SETUP_STANCE]
        self.assertTrue(before.get(DEFENDING))
        self.assertFalse(left.get(DEFENDING) or left.get(DODGING))
        self.choose(actor=self.wolf_ref)
        self.assertEqual(self.read().actor_acted, "")


class ActAgainTest(ResolveTestCase):
    """The Game Master's leave for an actor who has taken their action this
    turn to take one more: it lifts the refusal for one action, the log
    says so, and Undo takes it back."""

    def bite(self):
        return self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))

    def test_it_waits_until_the_actor_has_acted_and_then_allows_one_more(self):
        said = words().workbench
        name = self.wolf.display_name
        self.chosen()
        self.assertEqual(
            self.read().act_again_why_not, said.act_again_not_acted.format(name=name)
        )
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.act_again()
        self.assertEqual(
            str(refused.exception), said.act_again_not_acted.format(name=name)
        )
        self.assertNotIn(KIND_ACT_AGAIN, self.kinds())
        self.bite()
        read = self.read()
        self.assertTrue(read.actor_acted)
        self.assertEqual(read.act_again_why_not, "")
        leave = self.act_again()
        self.assertEqual(leave.kind, KIND_ACT_AGAIN)
        self.assertEqual(leave.message, words().log.act_again.format(name=name))
        self.assertTrue(leave.undoable)
        read = self.read()
        self.assertEqual((read.actor_acted, read.resolve_why_not), ("", ""))
        self.assertEqual(read.act_again_why_not, said.act_again_open.format(name=name))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.act_again()
        self.assertEqual(str(refused.exception), said.act_again_open.format(name=name))
        second = self.bite()
        self.assertEqual(
            second.payload[PAYLOAD_SETUP][combat.SETUP_LIFTED], [leave.sequence]
        )
        # One action, not a turn's worth: the next is refused again.
        read = self.read()
        self.assertTrue(read.actor_acted)
        self.assertEqual(read.resolve_why_not, read.actor_acted)
        self.assertEqual(read.act_again_why_not, "")
        self.assertEqual(self.kinds().count(KIND_ACTION), 2)

    def test_undoing_the_action_it_allowed_takes_it_back_too(self):
        first = self.bite_after_choosing()
        leave = self.act_again()
        second = self.bite()
        line = self.undo_last()
        self.assertEqual(line.payload[undo.PAYLOAD_UNDONE], second.sequence)
        self.assertIn(
            words().log.act_again_taken_back.format(name=self.wolf.display_name),
            line.lines,
        )
        leave.refresh_from_db()
        self.assertIsNotNone(leave.undone_at)
        read = self.read()
        self.assertTrue(read.actor_acted)
        self.assertEqual(read.act_again_why_not, "")
        # Undo goes on to the first blow, passing the leave taken back.
        self.assertEqual(self.shown_undo(), first.sequence)

    def bite_after_choosing(self):
        self.chosen()
        return self.bite()

    def test_the_leave_alone_is_undone_while_it_is_the_newest_line(self):
        first = self.bite_after_choosing()
        leave = self.act_again()
        self.assertEqual(self.shown_undo(), leave.sequence)
        line = self.undo_last()
        self.assertEqual(line.lines, [])
        read = self.read()
        self.assertTrue(read.actor_acted)
        self.assertEqual(read.act_again_why_not, "")
        self.assertEqual(self.shown_undo(), first.sequence)

    def test_a_leave_a_defend_set_by_hand_used_is_never_offered_by_undo(self):
        """A Defend set by hand is the fighter's action, so it uses the leave;
        the stance line is not one Undo takes back, and the leave it used is
        not offered in its place: Undo goes on to the blow before it."""
        first = self.bite_after_choosing()
        leave = self.act_again()
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        self.assertTrue(self.read().actor_acted)
        self.assertEqual(self.shown_undo(), first.sequence)
        self.undo_last()
        leave.refresh_from_db()
        self.assertIsNone(leave.undone_at)
        self.assertNotEqual(self.shown_undo(), leave.sequence)

    def test_a_leave_used_by_an_action_on_a_fighter_sealed_since_is_not_offered(
        self,
    ):
        """The action that used the leave is passed over, since it touched a
        character sealed since; the leave it used is passed over with it,
        not taken back on its own, and so is the first blow, which touched
        him too: Undo goes on to the line before the fight."""
        first = self.bite_after_choosing()
        leave = self.act_again()
        self.bite()
        falls.mark_dead(self.expedition.pk, self.game_master, self.kael_ref, "a fall")
        offered = self.shown_undo()
        assert offered is not None
        self.assertLess(offered, first.sequence)
        leave.refresh_from_db()
        self.assertIsNone(leave.undone_at)

    def test_a_page_drawn_before_the_leave_or_the_action_is_refused(self):
        self.chosen()
        before_the_blow = self.read().mark
        self.bite()
        with self.assertRaises(MovedOn):
            workbench.act_again(self.expedition.pk, self.game_master, before_the_blow)
        before_the_leave = self.shown()
        self.act_again()
        with self.assertRaises(MovedOn):
            workbench.resolve_chosen(
                self.expedition.pk,
                self.game_master,
                *before_the_leave,
                roller=Named((self.hit(),), (DAMAGE_FACE,)),
            )
        self.assertEqual(self.kinds().count(KIND_ACT_AGAIN), 1)
        self.assertEqual(self.kinds().count(KIND_ACTION), 1)

    def test_no_actor_chosen_is_refused(self):
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.act_again()
        self.assertEqual(str(refused.exception), words().workbench.choose_actor_first)
        self.assertEqual(self.read().act_again_why_not, "")

    def test_the_next_turn_lets_an_unused_leave_go(self):
        self.bite_after_choosing()
        self.act_again()
        self.next_turn()
        self.choose(actor=self.wolf_ref)
        read = self.read()
        self.assertEqual(read.actor_acted, "")
        self.assertEqual(
            read.act_again_why_not,
            words().workbench.act_again_not_acted.format(name=self.wolf.display_name),
        )

    def test_a_leave_let_go_by_the_next_turn_is_not_spent_by_that_turn_s_action(
        self,
    ):
        """An action in a later turn did not use a leave the turn before let
        go: once that action is undone, and the turn's initiative roll, Undo
        offers the leave."""
        self.bite_after_choosing()
        leave = self.act_again()
        self.next_turn()
        self.chosen()
        later = self.bite()
        self.assertFalse(workbench.leave_spent(self.expedition, leave))
        self.assertEqual(self.shown_undo(), later.sequence)
        self.undo_last()
        rolled = self.expedition.events.get(kind=KIND_INITIATIVE_ROLLED)
        self.assertEqual(self.shown_undo(), rolled.sequence)
        self.undo_last()
        self.assertEqual(self.shown_undo(), leave.sequence)

    def test_a_response_taken_by_the_leave_uses_the_target_s(self):
        """Kael's Defend against the wolf was his action. Each given leave,
        and Kael's Defend let go by hand, the wolf bites again and Kael
        Defends again: the blow uses both leaves, and its undo takes both
        back."""
        self.chosen(DEFENDING)
        self.bite()
        wolf_s = self.act_again()
        self.choose(actor=self.kael_ref)
        kael_s = self.act_again()
        self.assertTrue(self.read().actor_box)
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DEFENDING, False
        )
        self.chosen(DEFENDING)
        event = self.bite()
        self.assertEqual(
            event.payload[PAYLOAD_SETUP][combat.SETUP_LIFTED],
            [wolf_s.sequence, kael_s.sequence],
        )
        self.choose(actor=self.kael_ref)
        self.assertTrue(self.read().actor_acted)
        line = self.undo_last()
        taken_back = words().log.act_again_taken_back
        self.assertEqual(
            [
                said
                for said in line.lines
                if said
                in {
                    taken_back.format(name=self.wolf.display_name),
                    taken_back.format(name="Kael"),
                }
            ],
            [
                taken_back.format(name=self.wolf.display_name),
                taken_back.format(name="Kael"),
            ],
        )
        for leave in (wolf_s, kael_s):
            leave.refresh_from_db()
            self.assertIsNotNone(leave.undone_at)
        self.assertTrue(self.read().actor_acted)

    def test_an_own_action_taken_by_the_leave_uses_it(self):
        """Kael, whose blow was his action, given leave: Defend with Nobody
        the target is the action it allows, and its undo takes it back."""
        read = self.kael_at_the_wolf()
        letter = self.the_attack(read).letter
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter)
        self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        self.resolve_now(Named((2,)))
        leave = self.act_again()
        self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        self.choose(actor=self.kael_ref, target=workbench.NOBODY, letter="k")
        event = workbench.resolve_chosen(
            self.expedition.pk, self.game_master, self.read().mark, 0, ""
        )
        self.assertEqual(
            event.payload[PAYLOAD_SETUP], {combat.SETUP_LIFTED: [leave.sequence]}
        )
        line = self.undo_last()
        self.assertIn(words().log.act_again_taken_back.format(name="Kael"), line.lines)
        self.assertTrue(self.read().actor_acted)


class TheResolvingsRefusalsMirroredTest(ResolveTestCase):
    def test_a_character_on_a_live_board_waits_as_the_resolving_refuses(self):
        self.chosen()
        refused = words().refusals.in_a_live_fight.format(name="Kael")
        with mock.patch.object(
            character_services, "seated_in_a_live_fight", return_value=True
        ):
            read = self.read()
            self.assertEqual(read.resolve_why_not, refused)
            self.assertEqual(read.dice_why_not, refused)
            with self.assertRaises(ExpeditionRefusal) as resolving:
                self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertEqual(str(resolving.exception), refused)
        self.assertFalse(Pairing.objects.exists())

    def test_a_roll_the_commit_changes_is_refused_and_the_commit_undone(self):
        """The roll asked for is read again after the commit; one the commit
        changed (forced here: the pairing moved to a range, where the bite is
        a charge and asks for no die) is refused, and the commit, its seats,
        its facts and the stance are rolled back with it."""
        made = pair(self.expedition.pk, self.mira_ref, self.wolf_ref)
        letter = self.chosen(DEFENDING)
        self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=DEFENDING,
            modifier="2",
        )
        real_commit = workbench._commit

        def commit_then_move(*given):
            pairing, setup = real_commit(*given)
            self.assertIn(combat.SETUP_LEFT, setup)
            pairing.range_hexes = 3
            pairing.save(update_fields=["range_hexes"])
            return pairing, setup

        kinds = self.kinds()
        with (
            mock.patch.object(workbench, "_commit", commit_then_move),
            self.assertRaises(MovedOn),
        ):
            self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertEqual(self.kinds(), kinds)
        self.assertEqual(list(Pairing.objects.values_list("pk", flat=True)), [made.pk])
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assertEqual(self.read().modifier, 2)

    def test_dice_left_over_after_the_action_roll_the_line_back(self):
        """The action written ending before the dice held ran out means the
        figures changed under them: refused, and the line rolled back with
        the dice still held. Forced here by writing the line on dice of its
        own, so that none of those held is used."""
        self.chosen(DEFENDING)
        self.roll(Named((self.hit(),), (DAMAGE_FACE,)))
        stored = self.pairing()
        held = (list(stored.stated), list(stored.held_faces))
        real = workbench.resolve_action

        def on_dice_of_its_own(expedition, actor, pairing, letter, dice, **kwargs):
            own = HeldDice(held_dice(pairing.stated, pairing.held_faces))
            return real(expedition, actor, pairing, letter, own, **kwargs)

        kinds = self.kinds()
        with (
            mock.patch.object(workbench, "resolve_action", on_dice_of_its_own),
            self.assertRaises(ExpeditionRefusal) as refused,
        ):
            self.resolve_now()
        self.assertEqual(str(refused.exception), combat.stale_words())
        self.assertEqual(self.kinds(), kinds)
        stored = self.pairing()
        self.assertEqual((list(stored.stated), list(stored.held_faces)), held)


class UndoHandsBackTheSetupTest(ResolveTestCase):
    def test_undo_takes_the_blow_the_stance_and_the_engagement_back(self):
        self.chosen(DEFENDING)
        self.roll(Named((self.hit(),), (DAMAGE_FACE,)))
        self.resolve_now()
        self.undo_last()
        # The pairing and both seats the commit made are gone, the stance
        # on Kael's seat with them.
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())
        self.assertIsNone(self.read().outcome)

    def test_a_stance_held_before_the_response_is_put_back(self):
        """Kael dodging already, Defend chosen as his response: undoing the
        blow gives him his Dodge back, not no stance at all."""
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DODGING, True
        )
        self.chosen(DEFENDING)
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertEqual(self.kael_stance(), (True, False))
        line = self.undo_last()
        self.assertEqual(self.kael_stance(), (False, True))
        self.assertNotIn(words().log.undo_left_table.format(name="Kael"), line.lines)

    def test_a_pairing_changed_since_is_left_and_said(self):
        self.chosen(DEFENDING)
        event = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        pairing = self.pairing()
        set_facts(
            pairing.pk,
            arc=pairing.arc,
            range_hexes="",
            modifier=3,
        )
        line = self.undo_last()
        self.assertEqual(self.pairing().modifier, 3)
        self.assertIn(
            words().log.undo_pairing_left.format(
                attacker=self.wolf.display_name, target="Kael"
            ),
            line.lines,
        )
        # The stance the commit took is handed back all the same.
        self.assertEqual(self.kael_stance(), (False, False))
        self.assertTrue(event.payload[PAYLOAD_SETUP][combat.SETUP_MADE])

    def test_a_pairing_there_before_gets_its_facts_back(self):
        made = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        letter = self.chosen()
        self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
            modifier="2",
        )
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertEqual(self.pairing().modifier, 2)
        self.undo_last()
        self.assertEqual(self.pairing().pk, made.pk)
        self.assertEqual(self.pairing().modifier, 0)


class OwnActionTest(ResolveTestCase):
    """An option aimed at nobody, the actor's own action, taken on the
    workbench with Nobody the target (expeditions.resolve.resolve_own_action)."""

    def own(self, ref: str, letter: str) -> workbench.WorkbenchReading:
        """Choose a fighter's own action, Nobody the target."""
        self.choose(actor=ref)
        self.choose(actor=ref, target=workbench.NOBODY)
        return self.choose(actor=ref, target=workbench.NOBODY, letter=letter)

    def resolve_own(self):
        """Press Resolve as a page just drawn would: no die held or asked."""
        return workbench.resolve_chosen(
            self.expedition.pk, self.game_master, self.read().mark, 0, ""
        )

    def kael_seat(self) -> Seat | None:
        return Seat.objects.filter(member=self.kael).first()

    def test_each_own_option_is_taken_with_no_die_and_no_pairing(self):
        """Every option the workbench offers Kael with Nobody the target is
        resolved on his own table and written as one part, his: those
        beside him (the wolf set hand to hand with him) are read, never
        written. Each undone, his seat is as it was."""
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        wolf_before = list(Seat.objects.filter(figure=self.wolf).values())
        self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        offered = [option.letter for option in read.options if not option.why_not]
        self.assertIn("k", offered)
        said = words().workbench
        for letter in offered:
            with self.subTest(letter=letter):
                kael_before = Seat.objects.filter(member=self.kael).values()[0]
                read = self.choose(
                    actor=self.kael_ref, target=workbench.NOBODY, letter=letter
                )
                self.assertEqual(
                    (read.dice_why_not, read.resolve_why_not), (said.rolls_no_dice, "")
                )
                event = self.resolve_own()
                payload = event.payload
                self.assertEqual(event.kind, KIND_ACTION)
                self.assertIsNone(payload[resolve.PAYLOAD_PAIRING])
                self.assertEqual(payload[resolve.PAYLOAD_LETTER], letter)
                self.assertEqual(
                    [side[resolve.SEAT_REF] for side in payload[resolve.PAYLOAD_SEATS]],
                    [self.kael_ref],
                )
                self.assertEqual(payload[ROLLS], [])
                self.assertNotIn(PAYLOAD_SETUP, payload)
                self.assertEqual(
                    list(Seat.objects.filter(figure=self.wolf).values()), wolf_before
                )
                # One action a turn: his is taken.
                self.assertTrue(self.read().actor_acted)
                undo.undo(self.expedition.pk, self.game_master, event.sequence)
                self.assertEqual(
                    Seat.objects.filter(member=self.kael).values()[0], kael_before
                )
        defended = self.own(self.kael_ref, "k")
        self.assertEqual(defended.resolve_why_not, "")
        self.resolve_own()
        seat = self.kael_seat()
        assert seat is not None
        self.assertEqual(seat.table_state, {DEFENDING: True})

    def test_a_seat_saved_to_take_it_is_handed_back_by_its_undo(self):
        """Kael in no pairing has no seat; his own action saves one, which
        the line keeps, and its undo deletes it while it holds nothing."""
        self.assertIsNone(self.kael_seat())
        read = self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        letter = next(option.letter for option in read.options if not option.why_not)
        self.own(self.kael_ref, letter)
        event = self.resolve_own()
        seat = self.kael_seat()
        assert seat is not None
        self.assertEqual(event.payload[PAYLOAD_SETUP], {combat.SETUP_SEATS: [seat.pk]})
        undo.undo(self.expedition.pk, self.game_master, event.sequence)
        self.assertIsNone(self.kael_seat())

    def test_the_undo_keeps_a_seat_a_pairing_names(self):
        """Set against the wolf since, by another tab, the seat holds a
        pairing whose dice may come to depend on it: the undo keeps it."""
        read = self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        letter = next(option.letter for option in read.options if not option.why_not)
        self.own(self.kael_ref, letter)
        event = self.resolve_own()
        paired = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        undo.undo(self.expedition.pk, self.game_master, event.sequence)
        self.assertEqual(self.kael_seat(), paired.attacker)

    def test_after_a_blow_the_actor_s_own_action_waits_for_the_next_turn(self):
        self.chosen()
        self.resolve_now(Named((2,)))
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=workbench.NOBODY)
        self.assertTrue(read.actor_acted)
        self.assertEqual(read.resolve_why_not, read.actor_acted)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_own()
        self.assertEqual(str(refused.exception), read.actor_acted)

    def test_an_own_action_that_asks_for_a_die_is_refused_and_writes_nothing(self):
        """None the engine offers on a fighter's own table asks for a die,
        so the menu is patched: an attack with no target, which the engine
        rolls against whoever is beside him."""
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        seat = self.kael_seat()
        assert seat is not None
        rolling = mock.Mock(letter="j", target_id=None)
        rolling.name = combat.ATTACK
        stood = (self.kinds(), list(Seat.objects.order_by("pk").values()))
        with (
            mock.patch.object(resolve, "own_menu", return_value=[rolling]),
            self.assertRaises(ExpeditionRefusal) as refused,
            services.locked(self.expedition.pk, self.game_master) as expedition,
        ):
            resolve.resolve_own_action(expedition, self.game_master, seat, "j")
        self.assertEqual(str(refused.exception), words().refusals.own_action_rolls)
        self.assertEqual(
            (self.kinds(), list(Seat.objects.order_by("pk").values())), stood
        )

    def test_an_option_not_on_the_own_menu_is_refused_in_words(self):
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        seat = self.kael_seat()
        assert seat is not None
        for letter in ("zz", "j", "n", ""):
            with (
                self.subTest(letter=letter),
                self.assertRaises(ExpeditionRefusal) as refused,
                services.locked(self.expedition.pk, self.game_master) as expedition,
            ):
                resolve.resolve_own_action(expedition, self.game_master, seat, letter)
            self.assertEqual(
                str(refused.exception),
                words().refusals.not_on_own_menu.format(name="Kael"),
            )

    def test_a_player_takes_no_own_action(self):
        from django.core.exceptions import PermissionDenied

        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.own(self.kael_ref, "k")
        mark = self.read().mark
        with self.assertRaises(PermissionDenied):
            workbench.resolve_chosen(self.expedition.pk, self.player, mark, 0, "")
        self.assertFalse(self.expedition.events.filter(kind=KIND_ACTION).exists())

    def test_its_line_has_no_damage_to_set(self):
        """A fighter's own action hurts nobody: setting its damage by hand
        is refused before any part of the line is read for a target, and
        the workbench shows its lines alone."""
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.own(self.kael_ref, "k")
        event = self.resolve_own()
        refusal = words().refusals.damage_set_not_aimed
        self.assertEqual(damage_set.setting(self.expedition, event).why_not, refusal)
        with self.assertRaises(ExpeditionRefusal) as refused:
            damage_set.set_damage(
                self.expedition.pk,
                self.game_master,
                event.sequence,
                event.sequence,
                0,
                0,
            )
        self.assertEqual(str(refused.exception), refusal)
        outcome = self.read().outcome
        assert outcome is not None
        self.assertEqual(
            (outcome.written, outcome.losses, outcome.setting), (True, (), None)
        )
        self.assertEqual(outcome.entry, entry_of(event))


class ResolvePanelTest(HeldDicePanelTestCase):
    def test_resolve_from_the_page_writes_the_line_and_shows_it(self):
        bench = self.chosen()
        resolve_form = found(
            r'<form[^>]*action="[^"]*/workbench/resolve/".*?</form>', bench
        )
        self.assertNotRegex(
            resolve_form, r'id="expedition-workbench-resolve"[^>]* disabled'
        )
        answer = self.post("workbench_resolve", form_fields(resolve_form))
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(
            list(self.expedition.events.values_list("kind", flat=True)).count(
                KIND_ACTION
            ),
            1,
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertIn('id="expedition-workbench-outcome" data-written="true"', bench)
        self.assertIn(escape(words().workbench.outcome_written_heading), bench)
        # The actor has acted: Resolve is off, and says to move on.
        said = words().workbench
        acted = said.actor_has_acted.format(
            name=self.wolf.display_name, next_actor=said.next_actor_button
        )
        self.assertRegex(
            bench,
            r'id="expedition-workbench-resolve"[^>]* disabled '
            r'aria-describedby="expedition-workbench-dice-why-not"',
        )
        self.assertIn(escape(acted), bench)
        self.assertNotRegex(
            bench, r'id="expedition-workbench-next-actor"[^>]* disabled'
        )

    def test_act_again_is_off_until_the_actor_has_acted_then_writes_its_line(self):
        said = words().workbench
        name = self.wolf.display_name
        button = escape(said.act_again_button.format(name=name))
        act_again = r'<form[^>]*action="[^"]*/workbench/act-again/".*?</form>'
        bench = self.chosen()
        form = found(act_again, bench)
        self.assertIn(button, form)
        self.assertRegex(
            form,
            r'id="expedition-workbench-act-again"[^>]* disabled '
            r'aria-describedby="expedition-workbench-act-again-why-not"',
        )
        self.assertIn(escape(said.act_again_not_acted.format(name=name)), form)
        resolve_form = found(
            r'<form[^>]*action="[^"]*/workbench/resolve/".*?</form>', bench
        )
        answer = self.post("workbench_resolve", form_fields(resolve_form))
        bench = self.bench(answer.json()["panels"]["combat"])
        form = found(act_again, bench)
        self.assertNotRegex(form, r'id="expedition-workbench-act-again"[^>]* disabled')
        answer = self.post("workbench_act_again", form_fields(form))
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["said"], words().log.act_again.format(name=name))
        self.assertIn("log", answer.json()["panels"])
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertNotRegex(bench, r'id="expedition-workbench-resolve"[^>]* disabled')
        self.assertIn(
            escape(said.act_again_open.format(name=name)), found(act_again, bench)
        )

    def test_act_again_is_not_drawn_before_an_actor_is_chosen(self):
        self.assertNotIn("/workbench/act-again/", self.bench())

    def test_an_aimed_option_played_at_the_table_shows_disabled_with_its_reason(self):
        bench = self.bench()
        answer = self.post(
            "workbench_choose", {**self.form(bench), "actor": self.kael_ref}
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        answer = self.post(
            "workbench_choose", {**self.form(bench), "target": self.wolf_ref}
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        read = workbench.reading(self.expedition, self.game_master)
        assert read.exchange is not None
        aimed = [
            option.letter
            for option in read.exchange.options
            if option.aimed and not option.on_dashboard
        ]
        self.assertTrue(aimed)
        at_the_table = escape(words().workbench.played_at_the_table)
        for letter in aimed:
            with self.subTest(letter=letter):
                self.assertRegex(
                    bench,
                    rf'<input type="radio" name="letter" value="{letter}"[^>]* '
                    rf'disabled aria-describedby="expedition-workbench-option-'
                    rf'{letter}-why-not">',
                )
                self.assertIn(
                    f'id="expedition-workbench-option-{letter}-why-not">'
                    f"{at_the_table}<",
                    bench,
                )
                answer = self.post(
                    "workbench_choose", {**self.form(bench), "letter": letter}
                )
                self.assertEqual(answer.status_code, 400)
                draft = Workbench.objects.get(
                    expedition=self.expedition, game_master=self.game_master
                )
                self.assertEqual(draft.letter, "")

    def test_before_the_choices_resolve_is_disabled_with_the_dice_s_reason(self):
        bench = self.bench()
        self.assertRegex(
            bench,
            r'id="expedition-workbench-resolve"[^>]* disabled '
            r'aria-describedby="expedition-workbench-dice-why-not"',
        )
        self.assertNotIn('id="expedition-workbench-resolve-why-not"', bench)

    def test_partly_held_resolve_names_the_die_owed_beside_it(self):
        bench = self.chosen()
        state = found(r'<form[^>]*id="expedition-workbench-state".*?</form>', bench)
        face = re.search(r'id="expedition-workbench-line" data-face="(\d+)"', bench)
        assert face is not None
        answer = self.post(
            "workbench_state", {**form_fields(state), "total": face.group(1)}
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertRegex(
            bench,
            r'id="expedition-workbench-resolve"[^>]* disabled '
            r'aria-describedby="expedition-workbench-resolve-why-not"',
        )
        read = workbench.reading(self.expedition, self.game_master)
        self.assertIn(
            f'id="expedition-workbench-resolve-why-not">'
            f"{escape(read.resolve_why_not)}<",
            bench,
        )
