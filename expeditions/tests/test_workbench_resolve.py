"""Resolving on the combat workbench (tarmar-studio #427, slice 3b).

With every die held, the workbench shows what the dice would do before
anything is written; Resolve writes it, die by die as the dice were held,
or with none held commits the choices and rolls every die in one press. The
line carries what the workbench set up to hold the first die, and its undo
hands it back. A blow the panel's own row finishes against dice the
workbench holds is written the same way.
"""

import re
from unittest import mock

from django.utils.html import escape

from characters import services as character_services
from characters.models import Character
from expeditions import combat, resolve, undo, workbench
from expeditions.dice import DieOwed, HeldDice, HeldDie
from expeditions.events import record_event
from expeditions.models import KIND_ACTION, KIND_STANCE, Pairing, Seat, Workbench
from expeditions.resolve import PAYLOAD_SETUP, ROLL_STATED, ROLLS
from expeditions.seating import DEFENDING, DODGING, PRONE, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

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
        self.assertTrue(before.lines)
        self.assertEqual(read.resolve_why_not, "")
        self.assertEqual(self.kinds(), kinds)
        event = self.resolve_now()
        self.assertEqual(tuple(event.lines), before.lines)
        after = self.read().outcome
        assert after is not None
        self.assertTrue(after.written)
        self.assertEqual(after.lines, before.lines)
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
        made = combat.pair(
            self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref
        )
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
        read against the seat's previous line this turn; with none, by the
        Defend or Dodge it holds."""
        wolf = combat.pair(
            self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref
        ).target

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
        # Against the previous line: Dodge taken here.
        older_line({PRONE: True, DODGING: True})
        self.assertTrue(acted())
        self.next_turn()
        self.assertFalse(acted())
        # No previous line this turn: the Defend it holds.
        older_line({DEFENDING: True})
        self.assertTrue(acted())

    def test_a_response_that_lets_a_stance_go_is_no_action(self):
        """A response of none, given to a wolf whose seat holds a Defend
        from no line this turn, writes a stance with neither Defend nor
        Dodge: it is no action."""
        made = combat.pair(
            self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref
        )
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
        made = combat.pair(
            self.expedition.pk, self.game_master, self.mira_ref, self.wolf_ref
        )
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

    def test_a_pairing_changed_since_is_left_and_said(self):
        self.chosen(DEFENDING)
        event = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        pairing = self.pairing()
        combat.set_facts(
            self.expedition.pk,
            self.game_master,
            pairing.pk,
            arc=pairing.arc,
            range_hexes="",
            modifier=3,
            seen=combat.facts_mark(pairing),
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
        made = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, self.kael_ref
        )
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


class TheOldRowFinishesAHeldBlowTest(ResolveTestCase):
    def test_the_row_writes_the_real_faces_and_the_setup(self):
        """Dice the workbench holds, a die rolled here among them, finished
        by a total typed on the panel's own row: the line shows the rolled
        die as thrown and the typed one as stated, and carries the setup,
        which its undo hands back."""
        self.chosen(DEFENDING)
        hit = self.hit()
        self.state(hit)
        pairing = self.pairing()
        # As Roll dice keeps a die the site rolled: its faces beside it.
        pairing.held_faces = [[hit]]
        pairing.save(update_fields=["held_faces"])
        setup = dict(pairing.held_setup)
        row = combat.read_exchange(self.pairing())
        assert row.owed is not None
        event = resolve.state_die(
            self.expedition.pk,
            self.game_master,
            pairing.pk,
            row.owed.minimum,
            len(pairing.stated),
            row.asked_mark,
        )
        assert not isinstance(event, type(row.owed))
        self.assertEqual(event.kind, KIND_ACTION)
        flags = [roll[ROLL_STATED] for roll in event.payload[ROLLS]]
        self.assertEqual(flags[0], False)
        self.assertTrue(all(flags[1:]))
        self.assertTrue(any(f"[{hit}]" in line for line in event.lines))
        self.assertEqual(event.payload[PAYLOAD_SETUP], setup)
        self.undo_last()
        self.assertFalse(Pairing.objects.exists())
        self.assertFalse(Seat.objects.exists())

    def test_the_row_s_own_dice_set_up_nothing(self):
        made = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, self.kael_ref
        )
        row = combat.read_exchange(Pairing.objects.get(pk=made.pk))
        assert row.face is not None
        # A miss: the one die is every die.
        event = resolve.state_die(
            self.expedition.pk,
            self.game_master,
            made.pk,
            row.face - 1,
            0,
            row.asked_mark,
        )
        assert not isinstance(event, type(row.owed))
        self.assertNotIn(PAYLOAD_SETUP, event.payload)
        self.undo_last()
        self.assertTrue(Pairing.objects.filter(pk=made.pk).exists())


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
