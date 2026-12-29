"""Taking an action on the combat workbench (tarmar-studio #427).

Accept writes the action with every die of it thrown. The line carries what
the workbench set up to take it, and its undo hands it back. The workbench
moves on to the next actor. With Nobody the target, the actor's own action
(Defend, Sheathe, Pick up) is taken with no die and no pairing, through the
same resolving. The dice themselves are test_action_due.py's and
test_action_accept.py's.
"""

from unittest import mock

from django.utils.html import escape
from tarmar_engine.state import WeaponState

from battle.models import BattleEvent
from characters.models import Character
from expeditions import (
    action_due,
    combat,
    initiative,
    resolve,
    services,
    undo,
    workbench,
)
from expeditions.dice import HeldDice
from expeditions.events import record_event
from expeditions.log_entries import LogEntry, heading_of, plain_entry_of
from expeditions.models import (
    KIND_ACTION,
    KIND_STANCE,
    ExpeditionEvent,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.resolve import (
    PAYLOAD_ENGINE,
    PAYLOAD_SEATS,
    PAYLOAD_SETUP,
    ROLL_STATED,
    ROLLS,
)
from expeditions.seating import (
    DEFENDING,
    DODGING,
    PRONE,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    seated,
    weapon_kept,
)
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.table import ENGINE_EVENT_TYPE, ENGINE_MESSAGE, ENGINE_PAYLOAD
from expeditions.wording import words

from .helpers import (
    LiveBoard,
    action_form,
    action_shown,
    boxes_in_use,
    pair,
    response_wanted,
    set_facts,
    set_stance,
)
from .older_release import set_stance_on_the_card
from .test_encounter_views import found
from .test_held_dice import HeldDicePanelTestCase, HeldDiceTestCase
from .test_refine import form_fields
from .test_resolve import Named

#: A face of each damage die the tests roll: one every die has.
DAMAGE_FACE = 3


class ResolveTestCase(HeldDiceTestCase):
    def resolve_now(self, roller: Named | None = None) -> ExpeditionEvent:
        """Take the action chosen as a page just drawn would: its dice thrown
        by ``roller`` and accepted as they show."""
        read = self.read()
        thrown = action_due.throw(self.expedition.pk, self.game_master, roller=roller)
        shown = (
            action_due.Shown(read.mark, "", 0, "")
            if thrown is None
            else action_shown(read, thrown)
        )
        return action_due.accept(self.expedition.pk, self.game_master, shown, {})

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


class ResolveTest(ResolveTestCase):
    def test_rolled_dice_are_written_as_thrown_with_the_setup(self):
        """One press commits the choices and writes every die as it was
        thrown; the line keeps what was set up, and the stance stays until
        the line is undone."""
        self.chosen(DEFENDING)
        self.assertFalse(Seat.objects.exists())
        hit = self.hit()
        dice = Named((hit,), (DAMAGE_FACE,))
        event = self.resolve_now(dice)
        self.assertEqual(dice.waiting, [])
        self.assertEqual(event.kind, KIND_ACTION)
        setup = event.payload[PAYLOAD_SETUP]
        self.assertTrue(setup[combat.SETUP_MADE])
        self.assertEqual(
            sorted(setup[combat.SETUP_SEATS]),
            sorted(Seat.objects.values_list("pk", flat=True)),
        )
        self.assertEqual(len(event.payload[ROLLS]), 2)
        self.assertFalse(any(roll[ROLL_STATED] for roll in event.payload[ROLLS]))
        self.assertFalse(event.message.endswith(words().log.action_stated))
        self.assertTrue(any(f"[{hit}]" in line for line in event.lines))
        # Nothing is held on the pairing the way the release before did.
        self.assertEqual((self.pairing().stated, self.pairing().held_setup), ([], {}))
        self.assertEqual(self.kael_stance(), (True, False))

    def test_a_typed_die_and_a_rolled_die_are_each_written_as_they_were(self):
        self.chosen()
        hit = self.hit()
        read = self.read()
        thrown = action_due.throw(
            self.expedition.pk,
            self.game_master,
            roller=Named((hit + 1,), (DAMAGE_FACE,)),
        )
        assert thrown is not None
        event = action_due.accept(
            self.expedition.pk,
            self.game_master,
            action_shown(read, thrown),
            {thrown.rows[0].slot: hit},
        )
        flags = [roll[ROLL_STATED] for roll in event.payload[ROLLS]]
        self.assertEqual(flags, [True, False])
        self.assertTrue(event.message.endswith(words().log.action_stated))
        stated = words().log.stated_faces.format(total=hit, again="")
        self.assertEqual(sum(stated in line for line in event.lines), 1)
        self.assertTrue(any(f"[{DAMAGE_FACE}" in line for line in event.lines))

    def test_an_attack_no_longer_on_the_menu_is_refused(self):
        """The option gone from the menu: laid on a scratch table, the attack
        is refused in the configured words."""
        self.chosen()
        self.resolve_now(Named((2,)))
        with self.assertRaises(ExpeditionRefusal) as refused:
            combat.laid_attack(self.pairing(), "?")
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
                if on_dashboard:
                    _table, option = combat.laid_attack(pairing, letter)
                    self.assertEqual(option.letter, letter)
                    self.assertIs(resolve._option_for(pairing, menu, letter), meant)
                    continue
                for read_it in (
                    lambda letter=letter: combat.laid_attack(pairing, letter),
                    lambda letter=letter: resolve._option_for(pairing, menu, letter),
                ):
                    with self.assertRaises(ExpeditionRefusal) as resolving:
                        read_it()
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
                    workbench.action_why_not(read),
                    words().workbench.choose_option_first,
                )
                with self.assertRaises(ExpeditionRefusal) as resolving:
                    self.resolve_now(Named((10,), (DAMAGE_FACE,)))
                self.assertEqual(
                    str(resolving.exception), workbench.action_why_not(read)
                )
                self.assertEqual(self.kinds(), kinds)
                self.assertFalse(Pairing.objects.exists())
                self.assertFalse(Seat.objects.exists())


class OneActionATurnTest(ResolveTestCase):
    """A figure takes one action a turn: once the actor's line is written,
    the action's dice are off, pointing to Next actor."""

    def acted_words(self) -> str:
        said = words().workbench
        return said.actor_has_acted.format(
            name=self.wolf.display_name, next_actor=said.next_actor_button
        )

    def test_a_page_drawn_before_the_blow_is_refused(self):
        """A second tab's page, drawn before the blow was accepted, would write
        a second one: its mark holds the actor's action this turn."""
        self.chosen()
        thrown = action_due.throw(
            self.expedition.pk,
            self.game_master,
            roller=Named((self.hit(),), (DAMAGE_FACE,)),
        )
        assert thrown is not None
        stale = action_shown(self.read(), thrown)
        self.resolve_now()
        for press in (action_due.accept, action_due.change):
            with self.subTest(press=press), self.assertRaises(MovedOn):
                press(self.expedition.pk, self.game_master, stale, {})
        with self.assertRaises(MovedOn):
            action_due.roll(self.expedition.pk, self.game_master, stale)
        self.assertEqual(self.kinds().count(KIND_ACTION), 1)

    def test_the_page_drawn_after_says_the_actor_has_acted(self):
        letter = self.chosen()
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        # The workbench has moved on (issue #520); the wolf chosen again
        # for the same blow has acted, and is not offered it.
        self.assertNotEqual(self.read().actor, self.wolf_ref)
        self.choose(actor=self.wolf_ref)
        read = self.choose(actor=self.wolf_ref, target=self.kael_ref)
        self.assertTrue(all(option.is_free for option in read.options))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.choose(actor=self.wolf_ref, target=self.kael_ref, letter=letter)
        self.assertEqual(
            str(refused.exception), words().refusals.workbench_option_not_offered
        )
        self.assertEqual(workbench.action_why_not(read), self.acted_words())
        self.assertEqual(read.next_actor_why_not, "")
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_now()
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
        bitten Kael, so accepting moves the workbench to Kael; once he has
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
            workbench.action_why_not(self.read()),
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
            workbench.action_why_not(read),
            words().workbench.actor_has_acted_last.format(
                name=name, next_turn=words().combat_panel.next_turn_button
            ),
        )


class AResolveMovesOnTest(ResolveTestCase):
    """Issue #520: an action accepted moves the workbench to the next fighter
    in the turn's order who can act, as Next actor does, with nothing chosen
    for them. The action stays shown above the choices until the next is
    accepted or this one undone; Undo puts the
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

    def test_the_blow_stays_shown_until_the_next_action(self):
        event = self.blow()
        read = self.read()
        last = read.last_blow
        assert last is not None
        self.assertEqual(
            last.heading,
            words().workbench.last_blow_heading.format(
                actor=self.wolf.display_name, target=self.kael.name
            ),
        )
        self.assertEqual(last.entry, plain_entry_of(event, ()))
        # A choice for the next actor leaves it shown.
        nxt = read.actor
        read = self.choose(actor=nxt, target=workbench.NOBODY)
        self.assertEqual(read.last_blow, last)
        letter = next(option.letter for option in read.options if not option.why_not)
        read = self.choose(actor=nxt, target=workbench.NOBODY, letter=letter)
        assert read.actor_box is not None
        name = read.actor_box.card.name
        # Their own action resolved: it is the last blow now.
        own = self.resolve_now()
        last = self.read().last_blow
        assert last is not None
        self.assertEqual(
            last.heading, words().workbench.last_own_heading.format(actor=name)
        )
        self.assertEqual(last.entry, plain_entry_of(own, ()))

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
        self.choose(actor=nxt, target=workbench.NOBODY, letter=letter)
        self.resolve_now()
        self.undo_last()
        read = self.read()
        self.assertEqual((read.actor, read.target), (nxt, workbench.NOBODY))
        self.assertIsNone(read.last_blow)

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
        the wolf may take only out of melee, a longbow shot from six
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
                self.assertEqual(workbench.action_why_not(read), read.actor_acted)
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
        set_stance(self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True)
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
        """A Prone taken on the card, as it once was, while the response's
        Defend is held records the Defend in its table state; it did not take
        it, so undoing the blow gives the action back."""
        self.kael_strikes_the_wolf(DEFENDING)
        set_stance_on_the_card(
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
        self.assertEqual(workbench.action_why_not(read), refused)
        with self.assertRaises(ExpeditionRefusal) as resolving:
            self.resolve_now()
        self.assertEqual(str(resolving.exception), refused)
        self.assertFalse(Pairing.objects.exists())


class UndoHandsBackTheSetupTest(ResolveTestCase):
    def test_undo_takes_the_blow_the_stance_and_the_engagement_back(self):
        self.chosen(DEFENDING)
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.undo_last()
        # The pairing and both seats the commit made are gone, the stance
        # on Kael's seat with them.
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())
        self.assertIsNone(self.read().last_blow)

    def test_a_stance_held_before_the_response_is_put_back(self):
        """Kael dodging already, Defend chosen as his response: undoing the
        blow gives him his Dodge back, not no stance at all."""
        set_stance(self.expedition.pk, self.game_master, self.kael_ref, DODGING, True)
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

    def resolve_own(self) -> ExpeditionEvent:
        """Press Accept as a page just drawn would, no die thrown."""
        return self.resolve_now(Named())

    def test_one_that_ended_a_stance_gives_it_back_only_within_its_turn(self):
        """The next turn lets go of every stance, so an undo after it brings
        back none. No action the engine has today ends a stance of its own
        accord, so the line is made to say that this one ended a Dodge."""
        made = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        kael = Seat.objects.filter(pk=made.target_id)
        for turn_later in (False, True):
            with self.subTest(turn_later=turn_later):
                self.own(self.kael_ref, "k")
                event = self.resolve_own()
                [side] = event.payload[PAYLOAD_SEATS]
                side[TABLE_STATE_BEFORE], side[TABLE_STATE_AFTER] = {DODGING: True}, {}
                event.save(update_fields=["payload"])
                kael.update(table_state={})
                if turn_later:
                    self.next_turn()
                undo.undo(self.expedition.pk, self.game_master, event.sequence)
                self.assertEqual(
                    kael.get().table_state, {} if turn_later else {DODGING: True}
                )
                kael.update(table_state={})

    def test_what_it_did_is_said_without_the_engine_s_asides(self):
        """The log keeps the engine's line whole."""
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.own(self.kael_ref, "k")
        event = self.resolve_own()
        self.assertEqual(heading_of(event), "Kael defends (+4 TN vs melee this turn)")
        outcome = self.read().last_blow
        assert outcome is not None
        self.assertEqual(outcome.entry, LogEntry("Kael defends"))

    def test_a_weapon_out_of_every_hand_is_still_called_by_its_whole_name(self):
        """One lying on the ground, and one that broke as it was used."""
        made = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.own(self.kael_ref, "k")
        event = self.resolve_own()
        kept = weapon_kept(WeaponState(name="Sword (rusty)"))
        Seat.objects.filter(pk=made.target_id).update(ground_weapons=[kept])
        event.payload[PAYLOAD_ENGINE] = [
            {
                ENGINE_EVENT_TYPE: BattleEvent.STATUS,
                ENGINE_MESSAGE: line,
                ENGINE_PAYLOAD: told,
            }
            for line, told in (
                ("Kael drops their Sword (rusty) (fumble)", {}),
                (
                    "Kael's Pike (bent) breaks (second fumble)",
                    {"weapon": "Pike (bent)"},
                ),
            )
        ]
        event.lines = [one[ENGINE_MESSAGE] for one in event.payload[PAYLOAD_ENGINE]]
        event.save(update_fields=["payload", "lines"])
        outcome = self.read().last_blow
        assert outcome is not None
        self.assertEqual(
            [detail.text for detail in outcome.entry.details],
            ["Kael drops their Sword (rusty)", "Kael's Pike (bent) breaks"],
        )

    def kael_seat(self) -> Seat | None:
        return Seat.objects.filter(member=self.kael).first()

    def test_each_own_option_is_taken_with_no_die_and_no_pairing(self):
        """Every action the workbench offers Kael with Nobody the target is
        resolved on his own table and written as one part, his: those
        beside him (the wolf set in melee with him) are read, never
        written. Each undone, his seat is as it was."""
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        wolf_before = list(Seat.objects.filter(figure=self.wolf).values())
        self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        offered = [
            option.letter
            for option in read.options
            if not option.why_not and not option.is_free
        ]
        self.assertIn("k", offered)
        for letter in offered:
            with self.subTest(letter=letter):
                kael_before = Seat.objects.filter(member=self.kael).values()[0]
                read = self.choose(
                    actor=self.kael_ref, target=workbench.NOBODY, letter=letter
                )
                self.assertEqual(workbench.action_why_not(read), "")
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
        self.assertEqual(workbench.action_why_not(defended), "")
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
        self.assertEqual(workbench.action_why_not(read), read.actor_acted)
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
            resolve.resolve_own_action(
                expedition, self.game_master, seat, "j", HeldDice([])
            )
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
                resolve.resolve_own_action(
                    expedition, self.game_master, seat, letter, HeldDice([])
                )
            self.assertEqual(
                str(refused.exception),
                words().refusals.not_on_own_menu.format(name="Kael"),
            )

    def test_a_player_takes_no_own_action(self):
        from django.core.exceptions import PermissionDenied

        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.own(self.kael_ref, "k")
        shown = action_due.Shown(self.read().mark, "", 0, "")
        with self.assertRaises(PermissionDenied):
            action_due.accept(self.expedition.pk, self.player, shown, {})
        self.assertFalse(self.expedition.events.filter(kind=KIND_ACTION).exists())

    def test_the_workbench_shows_its_line_and_no_loss(self):
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.own(self.kael_ref, "k")
        event = self.resolve_own()
        outcome = self.read().last_blow
        assert outcome is not None
        self.assertEqual(outcome.losses, ())
        self.assertEqual(outcome.entry, plain_entry_of(event, ()))
        self.assertEqual(
            outcome.heading,
            words().workbench.last_own_heading.format(actor=self.kael.name),
        )


class ResolvePanelTest(HeldDicePanelTestCase):
    def test_accept_from_the_page_writes_the_line_and_shows_it(self):
        bench = self.chosen()
        form = action_form(bench)
        self.assertRegex(
            form,
            rf'formaction="{self.url("action_accept")}" id="expedition-action-accept"',
        )
        answer = self.post("action_accept", form_fields(boxes_in_use(form)))
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(
            list(self.expedition.events.values_list("kind", flat=True)).count(
                KIND_ACTION
            ),
            1,
        )
        bench = self.bench(answer.json()["panels"]["combat"])
        # The blow is drawn above the choices, and the workbench has moved on to
        # the next actor, nothing chosen for them (issue #520).
        said = words().workbench
        last = found(
            r'<div class="expedition-workbench-outcome" '
            r'id="expedition-workbench-last-blow">.*?'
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
        read = workbench.reading(self.expedition, self.game_master)
        self.assertNotIn(read.actor, ("", self.wolf_ref))
        self.assertEqual((read.target, read.letter, read.response), ("", "", ""))
        self.assert_the_action_waits(bench, said.choose_target_first)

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

    def test_wherever_there_is_no_accept_the_page_says_what_to_do(self):
        """From an empty workbench to its dice thrown, one choice at a time,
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
                self.assert_the_action_waits(bench, why_not)
        # The last choice made, the same element is live in the same place.
        bench = self.choose(bench, response=workbench.RESPONSE_NONE)
        self.assertNotIn("data-action-waiting", bench)
        self.assertEqual(self.why_no_accept(bench), "")
        form = action_form(bench)
        for button in ("1-attack-1-roll", "reroll", "accept"):
            tag = found(rf'<button[^>]*id="expedition-action-{button}"[^>]*>', form)
            self.assertNotIn(" disabled", tag)
        answer = self.post("action_accept", form_fields(boxes_in_use(form)))
        bench = self.bench(answer.json()["panels"]["combat"])
        bench = self.choose(bench, actor=self.kael_ref)
        acted = workbench.reading(self.expedition, self.game_master).actor_acted
        self.assertTrue(acted)
        self.assertEqual(self.why_no_accept(bench), acted)
        self.assertNotIn("data-roll", bench)

    def test_a_number_that_brings_another_roll_shows_it_thrown_beside_accept(self):
        """No die is asked for one at a time: a 20 typed has its confirming
        roll and its second damage roll thrown already."""
        fields = form_fields(boxes_in_use(action_form(self.chosen())))
        answer = self.post("action_change", {**fields, "total:1-attack-1": "20"})
        bench = self.bench(answer.json()["panels"]["combat"])
        self.assertEqual(self.why_no_accept(bench), "")
        shown = form_fields(boxes_in_use(action_form(bench)))
        thrown = [name for name in shown if name.startswith("total:")]
        self.assertGreaterEqual(len(thrown), 4)
        for name in thrown:
            with self.subTest(name=name):
                self.assertRegex(shown[name], r"^\d+$")
