"""Resolving on the combat workbench (tarmar-studio #427, slice 3b).

With every die held, the workbench shows what the dice would do before
anything is written; Resolve writes it, die by die as the dice were held,
or with none held commits the choices and rolls every die in one press. The
line carries what the workbench set up to hold the first die, and its undo
hands it back. A blow the panel's own row finishes against dice the
workbench holds is written the same way.
"""

import re

from django.utils.html import escape

from expeditions import combat, resolve, undo, workbench
from expeditions.dice import HeldDice, HeldDie
from expeditions.models import KIND_ACTION, Pairing, Seat
from expeditions.resolve import PAYLOAD_SETUP, ROLL_STATED, ROLLS
from expeditions.seating import DEFENDING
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
