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

from django.utils import timezone
from django.utils.html import escape

from characters.models import Character
from expeditions import (
    combat,
    damage_set,
    due,
    initiative,
    resolve,
    services,
    undo,
    workbench,
)
from expeditions.dice import DieOwed, HeldDice, HeldDie, held_dice
from expeditions.events import record_event
from expeditions.log_entries import entry_of
from expeditions.models import (
    KIND_ACTION,
    KIND_STANCE,
    ExpeditionEvent,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.resolve import PAYLOAD_SETUP, ROLL_STATED, ROLLS
from expeditions.seating import DEFENDING, DODGING, PRONE, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import (
    LiveBoard,
    accept_all,
    accept_form,
    bench_as_shown,
    pair,
    response_wanted,
    set_facts,
)
from .test_encounter_views import found
from .test_held_dice import HeldDicePanelTestCase, HeldDiceTestCase
from .test_refine import form_fields
from .test_resolve import Named

#: A face of each damage die the tests roll: one every die has.
DAMAGE_FACE = 3


def waits_for_a_roll() -> str:
    """Why Resolve is off while a roll waits to be accepted."""
    said = words().roll
    return words().workbench.resolve_waits.format(
        accept=said.accept_button, accept_rest=said.accept_rest_button
    )


class ResolveTestCase(HeldDiceTestCase):
    def resolve_now(self, roller: Named | None = None):
        """Press Resolve as a page just drawn would; or, while a roll waits
        and dice are named to throw, Accept all."""
        if roller is not None and not self.read().dice_why_not:
            return accept_all(self.expedition, self.game_master, roller)
        return workbench.resolve_chosen(
            self.expedition.pk, self.game_master, *self.shown()
        )

    def strike(
        self, actor: str, target: str, response: str = workbench.RESPONSE_NONE
    ) -> ExpeditionEvent:
        """Resolve the actor's attack on the target, a hit that fells
        nobody."""
        self.choose(actor=actor)
        read = self.choose(actor=actor, target=target)
        letter = self.the_attack(read).letter
        self.choose(actor=actor, target=target, letter=letter)
        self.choose(actor=actor, target=target, letter=letter, response=response)
        return self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))

    def undo_last(self):
        offered = self.shown_undo()
        assert offered is not None
        return undo.undo(self.expedition.pk, self.game_master, offered)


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
        # Written, it is the last blow, kept as the workbench moves on.
        after = self.read().last_blow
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
        self.assertEqual(read.resolve_why_not, waits_for_a_roll())
        kinds = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_now()
        self.assertEqual(str(refused.exception), read.resolve_why_not)
        self.assertEqual(self.kinds(), kinds)

    def test_before_the_choices_resolve_waits_as_the_dice_do(self):
        read = self.choose(actor="")
        self.assertEqual(read.resolve_why_not, words().workbench.choose_actor_first)
        self.assertEqual(read.resolve_why_not, read.dice_why_not)
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref)
        letter = self.the_attack(read).letter
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref, letter=letter)
        self.assertEqual(read.resolve_why_not, response_wanted("Kael", DEFENDING))
        with self.assertRaises(ExpeditionRefusal):
            self.resolve_now(Named((10,), (DAMAGE_FACE,)))
        self.assertFalse(Pairing.objects.exists())


class ResolveTest(ResolveTestCase):
    def test_rolled_dice_are_written_as_thrown_with_the_setup(self):
        self.chosen(DEFENDING)
        hit = self.hit()
        self.roll(Named((hit,), (DAMAGE_FACE,)))
        setup = dict(self.pairing().held_setup)
        event = self.resolve_now()
        self.assertEqual(event.kind, KIND_ACTION)
        self.assertEqual(event.payload[PAYLOAD_SETUP], setup)
        self.assertTrue(event.payload[ROLLS])
        self.assertFalse(any(roll[ROLL_STATED] for roll in event.payload[ROLLS]))
        self.assertFalse(event.message.endswith(words().log.action_stated))
        self.assertTrue(any(f"[{hit}]" in line for line in event.lines))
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
        stated = words().log.stated_faces.format(total=hit, again="")
        self.assertEqual(sum(stated in line for line in event.lines), 1)
        self.assertTrue(any(f"[{DAMAGE_FACE}" in line for line in event.lines))

    def test_with_no_die_held_one_press_commits_and_rolls_every_die(self):
        """A monster's blow by one press: the choices committed and every
        die rolled on the site's roller, the setup in the line."""
        self.chosen(DEFENDING)
        self.assertFalse(Seat.objects.exists())
        # Resolve itself is off: the roll is there to accept.
        self.assertEqual(self.read().resolve_why_not, waits_for_a_roll())
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_now()
        self.assertEqual(str(refused.exception), waits_for_a_roll())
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
        hit = self.hit()
        page, showing = bench_as_shown(self.expedition, self.game_master, Named((hit,)))
        self.resolve_now(Named((DAMAGE_FACE,)))
        for press in (
            lambda: workbench.resolve_chosen(
                self.expedition.pk,
                self.game_master,
                *stale,
                accepted=HeldDie(hit),
                roller=Named((DAMAGE_FACE,)),
            ),
            lambda: due.accept_all(self.expedition.pk, self.game_master, page, showing),
            lambda: due.accept(self.expedition.pk, self.game_master, page, showing),
        ):
            with self.subTest(press=press), self.assertRaises(MovedOn):
                press()
        self.assertEqual(self.kinds().count(KIND_ACTION), 1)

    def test_the_page_drawn_after_says_the_actor_has_acted(self):
        letter = self.chosen()
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        # The workbench has moved on (issue #520); the wolf chosen again
        # for the same blow has acted.
        self.assertNotEqual(self.read().actor, self.wolf_ref)
        self.choose(actor=self.wolf_ref, target=self.kael_ref, letter=letter)
        read = self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        self.assertEqual(read.resolve_why_not, self.acted_words())
        self.assertEqual(read.dice_why_not, self.acted_words())
        self.assertEqual(read.next_actor_why_not, "")
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertEqual(str(refused.exception), self.acted_words())
        self.assertEqual(self.kinds().count(KIND_ACTION), 1)
        # Undone, the blow was never taken: the actor may act again, the
        # workbench back on the wolf and Kael.
        self.undo_last()
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.wolf_ref, self.kael_ref))
        self.assertEqual(read.actor_acted, "")

    def test_the_last_who_can_act_is_pointed_to_next_turn(self):
        """With everyone else acted or unable to act, Next actor is off; the
        reason points to Next turn instead. Mira is dead and the wolf has
        bitten Kael, so a Resolve moves the workbench to Kael; once he has
        struck the wolf there is nobody left, and it stays on him."""
        Character.objects.filter(pk=self.mira.pk).update(
            is_alive=False, death_cause="a fall"
        )
        self.chosen()
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        read = self.read()
        self.assertEqual(read.actor, self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=self.wolf_ref)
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
        # The rolls for initiative still owed hold the turn open (#583).
        self.assertEqual(
            self.read().resolve_why_not,
            words().workbench.actor_has_acted_owed.format(
                name=name, owed=words().workbench.initiative_still_owed
            ),
        )
        self.roll_initiative_as_shown()
        read = self.read()
        # Nobody to move on to: the workbench stays on Kael (issue #520).
        self.assertEqual((read.actor, read.target), (self.kael_ref, self.wolf_ref))
        self.assertEqual(read.next_actor_why_not, words().workbench.next_actor_none)
        self.assertEqual(
            read.resolve_why_not,
            words().workbench.actor_has_acted_last.format(
                name=name, next_turn=words().combat_panel.next_turn_button
            ),
        )


class AResolveMovesOnTest(ResolveTestCase):
    """Issue #520: a Resolve that writes its line moves the workbench to the
    next fighter in the turn's order who can act, as Next actor does, with
    nothing chosen for them. The action stays shown above the choices, its
    damage control with it, until the next Resolve or Undo; Undo puts the
    workbench back on its actor and target."""

    def blow(self, modifier: int = 0) -> ExpeditionEvent:
        """The wolf's bite on Kael, typed so that it hits and leaves him
        standing, at the modifier given."""
        letter = self.chosen()
        if modifier:
            self.choose(
                actor=self.wolf_ref,
                target=self.kael_ref,
                letter=letter,
                response=workbench.RESPONSE_NONE,
                modifier=modifier,
            )
        return self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))

    def test_the_next_actor_is_chosen_with_nothing_chosen_for_them(self):
        self.chosen()
        expected = self.read().next_actor
        self.assertNotIn(expected, ("", self.wolf_ref))
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        read = self.read()
        self.assertEqual(read.actor, expected)
        self.assertEqual((read.target, read.letter, read.response), ("", "", ""))
        self.assertEqual(read.target_why_not, "")
        self.assertEqual(read.options_why_not, words().workbench.choose_target_first)
        draft = self.draft()
        self.assertEqual(
            (draft.arc, draft.range_hexes, draft.modifier),
            (workbench.ARC_FRONT, None, 0),
        )

    def test_the_blow_stays_shown_until_the_next_resolve(self):
        event = self.blow()
        read = self.read()
        last = read.last_blow
        assert last is not None and last.setting is not None
        self.assertEqual(
            last.heading,
            words().workbench.last_blow_heading.format(
                actor=self.wolf.display_name, target=self.kael.name
            ),
        )
        self.assertEqual(last.entry, entry_of(event))
        self.assertEqual(last.setting.action, event.sequence)
        self.assertIsNone(read.outcome)
        # A choice for the next actor leaves it shown.
        nxt = read.actor
        read = self.choose(actor=nxt, target=workbench.NOBODY)
        self.assertEqual(read.last_blow, last)
        letter = next(option.letter for option in read.options if not option.why_not)
        read = self.choose(actor=nxt, target=workbench.NOBODY, letter=letter)
        assert read.actor_box is not None
        name = read.actor_box.card.name
        # Their own action resolved: it is the last blow now.
        own = workbench.resolve_chosen(
            self.expedition.pk, self.game_master, read.mark, 0, ""
        )
        last = self.read().last_blow
        assert last is not None
        self.assertEqual(
            last.heading, words().workbench.last_own_heading.format(actor=name)
        )
        self.assertEqual(last.entry, entry_of(own))

    def test_undo_takes_back_the_blow_and_returns_to_its_actor_and_target(self):
        """Undo of the blow: nothing is shown above the choices, not even an
        earlier action of the turn, and the workbench is back on the wolf and
        Kael with the facts chosen for them, the option chosen anew."""
        event = self.blow(modifier=2)
        self.assertNotEqual(self.read().actor, self.wolf_ref)
        self.undo_last()
        self.assertIsNotNone(ExpeditionEvent.objects.get(pk=event.pk).undone_at)
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.wolf_ref, self.kael_ref))
        self.assertEqual((read.letter, read.response), ("", ""))
        self.assertEqual(read.modifier, 2)
        self.assertEqual(read.actor_acted, "")
        self.assertIsNone(read.last_blow)

    def test_an_earlier_action_is_not_shown_once_the_last_is_undone(self):
        self.blow()
        nxt = self.read().actor
        self.choose(actor=nxt, target=workbench.NOBODY)
        read = self.read()
        letter = next(option.letter for option in read.options if not option.why_not)
        read = self.choose(actor=nxt, target=workbench.NOBODY, letter=letter)
        workbench.resolve_chosen(self.expedition.pk, self.game_master, read.mark, 0, "")
        self.undo_last()
        read = self.read()
        self.assertEqual((read.actor, read.target), (nxt, workbench.NOBODY))
        self.assertIsNone(read.last_blow)

    def test_undo_of_a_damage_setting_keeps_the_blow_shown(self):
        """Undo takes back the newest line: the blow's damage set by hand,
        not the blow. The blow stays shown, its damage as the rules left
        it, and the workbench stays where it moved on to."""
        event = self.blow()
        moved_to = self.read().actor
        setting = damage_set.setting(self.expedition, event)
        damage_set.set_damage(
            self.expedition.pk,
            self.game_master,
            event.sequence,
            setting.seen,
            setting.fatigue + 1,
            setting.body,
        )
        self.undo_last()
        read = self.read()
        assert read.last_blow is not None and read.last_blow.setting is not None
        self.assertEqual(read.last_blow.setting.fatigue, setting.fatigue)
        self.assertEqual(read.actor, moved_to)

    def test_undo_leaves_the_workbench_on_a_pair_holding_dice(self):
        """Dice held for the next actor's pair lock the workbench on it, as
        they lock Next actor: an Undo of the blow before takes the blow
        back but leaves the workbench where the dice are."""
        self.blow()
        nxt = self.read().actor
        target = self.wolf_ref if nxt != self.wolf_ref else self.kael_ref
        read = self.choose(actor=nxt, target=target)
        letter = self.the_attack(read).letter
        self.choose(actor=nxt, target=target, letter=letter)
        self.choose(
            actor=nxt, target=target, letter=letter, response=workbench.RESPONSE_NONE
        )
        self.state(self.hit())
        self.assertNotEqual(self.read().held, "")
        self.undo_last()
        read = self.read()
        self.assertEqual((read.actor, read.target), (nxt, target))
        self.assertNotEqual(read.held, "")

    def test_a_new_turn_shows_no_blow(self):
        self.blow()
        self.next_turn()
        self.assertIsNone(self.read().last_blow)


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

    def mira_strikes_the_wolf(self) -> ExpeditionEvent:
        """Mira's blow at the wolf, who lets it come, missed as Kael's is."""
        read = self.mira_at_the_wolf()
        letter = read.letter
        read = self.choose(
            actor=self.mira_ref,
            target=self.wolf_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        assert read.exchange is not None and read.exchange.face is not None
        self.assertGreater(read.exchange.face, 2)
        return self.resolve_now(Named((2,)))

    def the_wolf_acts_after_kael(self) -> None:
        """Pin the turn's order to Kael, the wolf, then Mira, so that the
        wolf is the one Next actor would name after Kael had it not acted."""
        self.roll_initiative_as_shown(Named((2,), (5,), (3,)))
        for ref, total in (
            (self.kael_ref, 50),
            (self.wolf_ref, 40),
            (self.mira_ref, 30),
        ):
            self.set_initiative_as_shown(ref, total)
        self.expedition.refresh_from_db()
        order = initiative.of_turn(self.expedition)
        assert order is not None
        self.assertEqual(
            [entry[initiative.REF] for entry in order],
            [self.kael_ref, self.wolf_ref, self.mira_ref],
        )

    def test_a_resolve_and_next_actor_pass_over_the_defender(self):
        """The wolf's Defend or Dodge in answer to Kael was its action: the
        Resolve moves the workbench past it to Mira, and once Mira has
        struck too, nobody in the order is left to act."""
        self.the_wolf_acts_after_kael()
        for response in (DEFENDING, DODGING):
            with self.subTest(response=response):
                self.kael_strikes_the_wolf(response)
                read = self.read()
                self.assertEqual(read.actor, self.mira_ref)
                self.mira_strikes_the_wolf()
                read = self.read()
                self.assertEqual((read.actor, read.next_actor), (self.mira_ref, ""))
                self.assertEqual(
                    read.next_actor_why_not, words().workbench.next_actor_none
                )
                self.undo_last()
                self.undo_last()

    def test_a_defend_taken_by_hand_is_passed_over_as_well(self):
        """The wolf's Defend taken by hand, as a stance line, is its action
        too: Next actor from Kael names Mira, and so does Kael's Resolve,
        though the wolf lets the stance go in answer to the blow (so that
        only the stance line holds the action)."""
        self.the_wolf_acts_after_kael()
        self.kael_at_the_wolf()
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        read = self.read()
        self.assertEqual(read.next_actor, self.mira_ref)
        letter = self.the_attack(read).letter
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter)
        read = self.choose(
            actor=self.kael_ref,
            target=self.wolf_ref,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        assert read.exchange is not None and read.exchange.face is not None
        self.assertGreater(read.exchange.face, 2)
        event = self.resolve_now(Named((2,)))
        _, left = event.payload[PAYLOAD_SETUP][combat.SETUP_STANCE]
        self.assertFalse(left.get(DEFENDING) or left.get(DODGING))
        self.assertEqual(self.read().actor, self.mira_ref)

    def test_a_stance_taken_by_hand_over_a_response_s_defend_is_no_action(self):
        """A Prone taken by hand while the response's Defend is held records
        the Defend in its table state; it did not take it, so with the blow
        taken back the action is there again."""
        blow = self.kael_strikes_the_wolf(DEFENDING)
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, PRONE, True
        )
        # Undo stops at the Prone: the blow's line marked, as an undo would.
        blow.undone_at = timezone.now()
        blow.save(update_fields=["undone_at"])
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


class TheResolvingsRefusalsMirroredTest(LiveBoard, ResolveTestCase):
    def test_a_character_on_a_live_board_waits_as_the_resolving_refuses(self):
        """The target chosen, then taken by a live battle: they read as not
        chosen, for the resolving's own reason (issue #522)."""
        self.chosen()
        self.on_a_live_board(self.kael)
        refused = words().workbench.target_unchosen.format(
            reason=self.refusal_of("Kael")
        )
        read = self.read()
        self.assertEqual(read.resolve_why_not, refused)
        self.assertEqual(read.dice_why_not, refused)
        with self.assertRaises(ExpeditionRefusal) as resolving:
            workbench.resolve_chosen(
                self.expedition.pk, self.game_master, read.mark, 0, ""
            )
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

        def commit_then_move(*given, **keywords):
            pairing, setup = real_commit(*given, **keywords)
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
                # One action a turn: his is taken, and the workbench has
                # moved on from him (issue #520).
                self.assertNotEqual(self.read().actor, self.kael_ref)
                self.assertTrue(workbench._has_acted(self.expedition, self.kael_ref))
                undo.undo(self.expedition.pk, self.game_master, event.sequence)
                self.assertEqual(
                    Seat.objects.filter(member=self.kael).values()[0], kael_before
                )
                # Undone, the workbench is back on Kael, acting alone.
                read = self.read()
                self.assertEqual(
                    (read.actor, read.target), (self.kael_ref, workbench.NOBODY)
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
        outcome = self.read().last_blow
        assert outcome is not None
        self.assertEqual(
            (outcome.written, outcome.losses, outcome.setting), (True, (), None)
        )
        self.assertEqual(outcome.entry, entry_of(event))
        self.assertEqual(
            outcome.heading,
            words().workbench.last_own_heading.format(actor=self.kael.name),
        )


class ResolvePanelTest(HeldDicePanelTestCase):
    def test_accept_all_from_the_page_writes_the_line_and_shows_it(self):
        bench = self.chosen()
        form = accept_form(bench)
        self.assertRegex(
            form,
            r'id="expedition-workbench-roll-accept-all"[^>]* '
            rf'formaction="{self.url("workbench_resolve")}"',
        )
        answer = self.post("workbench_resolve", form_fields(form))
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(
            list(self.expedition.events.values_list("kind", flat=True)).count(
                KIND_ACTION
            ),
            1,
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        # The blow is drawn above the choices, with its damage control, and
        # the workbench has moved on to the next actor, nothing chosen for
        # them (issue #520).
        said = words().workbench
        last = found(
            r'<div class="expedition-workbench-outcome" '
            r'id="expedition-workbench-last-blow" data-written="true">.*?'
            r'id="expedition-workbench-form"',
            bench,
        )
        self.assertIn(
            escape(
                said.last_blow_heading.format(
                    actor=self.wolf.display_name, target=self.kael.name
                )
            ),
            last,
        )
        self.assertIn('id="expedition-workbench-set"', last)
        self.assertNotIn('id="expedition-workbench-outcome"', bench)
        read = workbench.reading(self.expedition, self.game_master)
        self.assertNotIn(read.actor, ("", self.wolf_ref))
        self.assertEqual((read.target, read.letter, read.response), ("", "", ""))
        self.assert_the_roll_waits(bench, said.choose_target_first)

    def test_an_aimed_option_played_at_the_table_is_not_listed_and_is_refused(self):
        """Issue #518: the page lists only what can be chosen; a page that
        still posts an option played at the table is refused, and the
        draft keeps no option."""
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
        self.assertNotIn(at_the_table, bench)
        for letter in aimed:
            with self.subTest(letter=letter):
                self.assertNotIn(f'name="letter" value="{letter}"', bench)
                answer = self.post(
                    "workbench_choose", {**self.form(bench), "letter": letter}
                )
                self.assertEqual(answer.status_code, 400)
                self.assertEqual(
                    answer.json()["error"], words().workbench.played_at_the_table
                )
                draft = Workbench.objects.get(
                    expedition=self.expedition, game_master=self.game_master
                )
                self.assertEqual(draft.letter, "")

    def test_wherever_there_is_no_resolve_the_page_says_what_to_do(self):
        """From an empty workbench to a roll waiting, one choice at a time,
        then on one who has acted. (After Next turn: test_workbench_next_turn.)"""
        said = words().workbench
        bench = self.bench()
        for given, why_not in (
            ({"actor": ""}, said.choose_actor_first),
            ({"actor": self.kael_ref}, said.choose_target_first),
            ({"target": self.wolf_ref}, said.choose_option_first),
            (
                {"letter": ""},
                response_wanted(self.wolf.display_name, DEFENDING),
            ),
        ):
            with self.subTest(given=given):
                if "letter" in given:
                    read = workbench.reading(self.expedition, self.game_master)
                    assert read.exchange is not None
                    given = {"letter": read.exchange.priced_letter}
                bench = self.choose(bench, **given)
                self.assert_the_roll_waits(bench, why_not)
        # The last choice made, the same element is live in the same place.
        bench = self.choose(bench, response=workbench.RESPONSE_NONE)
        self.assertNotIn("data-roll-waiting", bench)
        self.assertEqual(self.why_no_resolve(bench), "")
        roll = found(
            r'<div class="expedition-roll" id="expedition-workbench-roll".*?</div>',
            bench,
        )
        self.assertNotIn(" disabled", roll)
        self.assertIn(escape(words().roll.accept_rest_button), roll)
        answer = self.post("workbench_resolve", form_fields(accept_form(bench)))
        bench = self.bench(answer.json()["panels"]["combat"])
        bench = self.choose(bench, actor=self.kael_ref)
        acted = workbench.reading(self.expedition, self.game_master).actor_acted
        self.assertTrue(acted)
        self.assertEqual(self.why_no_resolve(bench), acted)
        self.assertNotIn("data-roll", bench)

    def test_partly_held_there_is_no_resolve_but_the_next_die_s_own_buttons(self):
        bench = self.chosen()
        state = accept_form(bench)
        face = re.search(r'id="expedition-workbench-line" data-face="(\d+)"', bench)
        assert face is not None
        answer = self.post(
            "workbench_state", {**form_fields(state), "total": face.group(1)}
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertEqual(self.why_no_resolve(bench), "")
        for button in ("accept", "accept-all"):
            self.assertIn(f'id="expedition-workbench-roll-{button}"', bench)
