"""A fighter held by a live battle on the hex board (tarmar-studio #522).

Their wounds are the battle's to write, so the resolving refuses them. These
tests hold the workbench to saying so before anything is chosen: they stay in
Select actor and Select target, disabled with the reason, the battle linked
beside; a Resolve and Next actor pass over them, and a turn with nobody else
left to act points to Next turn.
"""

import re

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils.safestring import mark_safe

from battle.models import Battle, BattleCombatant
from battle.wording import listed_markup
from characters import services as character_services
from characters.models import Character
from common.test_helpers import create_character
from common.wording import fill_with_markup
from expeditions import combat, services, workbench
from expeditions.combat import member_ref
from expeditions.dice import HeldDie
from expeditions.models import ExpeditionFigure, Pairing
from expeditions.seating import DEFENDING, DODGING
from expeditions.services import ExpeditionRefusal
from expeditions.wording import words
from gm.models import GMSession
from parties.models import PartyMembership

from .helpers import LiveBoard, pair, set_stance
from .older_release import hold_the_old_way
from .test_combat import TableTestCase
from .test_encounter_views import found
from .test_resolve import Named
from .test_workbench import WorkbenchPanelTestCase
from .test_workbench_resolve import ResolveTestCase


class TheLiveFightReaderTest(LiveBoard, TableTestCase):
    def test_it_names_the_battle_until_the_battle_lets_the_character_go(self):
        self.assertEqual(character_services.live_fights_of([self.mira.pk]), {})
        battle = self.on_a_live_board(self.mira)
        self.assertEqual(
            character_services.live_fights_of([self.mira.pk]),
            {self.mira.pk: (battle,)},
        )
        self.assertTrue(character_services.seated_in_a_live_fight(self.mira))
        for freed in (
            {"status": Battle.STATUS_FINISHED},
            {"is_deleted": True},
            {"writes_to_records": False},
        ):
            with self.subTest(freed=freed):
                was = {name: getattr(battle, name) for name in freed}
                Battle.objects.filter(pk=battle.pk).update(**freed)
                self.assertEqual(character_services.live_fights_of([self.mira.pk]), {})
                self.assertFalse(character_services.seated_in_a_live_fight(self.mira))
                Battle.objects.filter(pk=battle.pk).update(**was)

    def test_everyone_at_the_table_is_read_in_one_query(self):
        """The members and the people standing, each with their own battle."""
        person = self.a_person().character
        assert person is not None
        ford = self.on_a_live_board(self.mira)
        mill = self.on_a_live_board(person, name="The Mill")
        with self.assertNumQueries(1):
            fights = services.live_fights(self.expedition)
        self.assertEqual(fights, {self.mira.pk: (ford,), person.pk: (mill,)})

    def test_every_battle_that_holds_a_character_is_named_in_one_query(self):
        """Issue #574: each once, the oldest first, and one that lets them go
        leaves the rest."""
        held_by = tuple(
            self.on_a_live_board(self.mira, name=name)
            for name in ("The Ford", "The Mill", "The Weir")
        )
        with self.assertNumQueries(1):
            fights = services.live_fights(self.expedition)
        self.assertEqual(fights, {self.mira.pk: held_by})
        Battle.objects.filter(pk=held_by[0].pk).update(is_deleted=True)
        self.assertEqual(
            services.live_fights(self.expedition), {self.mira.pk: held_by[1:]}
        )

    def test_a_battle_in_two_game_master_sessions_is_named_once(self):
        """The query joins the sessions, which brings its seat back twice."""
        battle = self.on_a_live_board(self.mira)
        for _number in range(2):
            session = GMSession.objects.create(user=self.game_master, battle=battle)
            session.characters.add(self.mira)
        self.assertEqual(
            services.live_fights(self.expedition), {self.mira.pk: (battle,)}
        )


class InABattleTestCase(LiveBoard, ResolveTestCase):
    """Mira, of the party, on the board of a live battle."""

    def setUp(self):
        super().setUp()
        self.battle = self.on_a_live_board(self.mira)
        self.mira_held = self.refusal_of("Mira")


class AHeldFighterIsNotChosenTest(InABattleTestCase):
    def test_they_are_in_neither_list_and_cannot_be_chosen(self):
        """The battle that holds them is named beside the lists (#582)."""
        self.choose(actor=self.kael_ref)
        read = self.read()
        for name, entries, shown in (
            ("actors", read.actors, read.shown_actors),
            ("targets", read.targets, read.shown_targets),
        ):
            with self.subTest(entries=name):
                mira = next(one for one in entries if one.ref == self.mira_ref)
                self.assertEqual(mira.why_not, self.mira_held)
                self.assertNotIn(mira, shown)
        for given in (
            {"actor": self.mira_ref},
            {"actor": self.kael_ref, "target": self.mira_ref},
        ):
            with self.subTest(given=given):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.choose(**given)
                self.assertEqual(str(refused.exception), self.mira_held)
        self.assertEqual(
            [(card.ref, card.battles) for card in read.in_battle],
            [(self.mira_ref, (self.battle,))],
        )

    def test_a_pairing_s_select_is_off_either_way_round(self):
        pair(self.expedition.pk, self.mira_ref, self.wolf_ref)
        pair(self.expedition.pk, self.wolf_ref, self.mira_ref)
        entries = self.read().pairings
        self.assertEqual(len(entries), 2)
        for entry in entries:
            with self.subTest(pairing=entry.title):
                self.assertEqual(entry.select_why_not, self.mira_held)
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.choose(pairing=entry.pairing_id)
                self.assertEqual(str(refused.exception), self.mira_held)

    def test_a_fallen_fighter_is_left_out_of_the_targets_though_held(self):
        """And the battle's hold on them is not said: their death is what
        keeps them from being chosen."""
        self.choose(actor=self.kael_ref)
        Character.objects.filter(pk=self.mira.pk).update(
            is_alive=False, death_cause="a fall"
        )
        read = self.read()
        self.assertNotIn(self.mira_ref, [one.ref for one in read.shown_targets])
        mira = next(one for one in read.actors if one.ref == self.mira_ref)
        self.assertEqual(mira.why_not, words().combat_panel.is_dead.format(name="Mira"))
        self.assertEqual(read.in_battle, ())

    def test_one_chosen_before_the_battle_took_them_reads_as_not_chosen(self):
        said = words().workbench
        kael_held = self.refusal_of("Kael")
        self.chosen()
        self.on_a_live_board(self.kael, name="The Mill")
        read = self.read()
        self.assertEqual(read.target, "")
        # Mira is held already, so there is nobody else to attack.
        instead = said.nobody_to_attack.format(end_turn=said.end_turn_button)
        self.assertEqual(
            workbench.action_why_not(read),
            said.target_unchosen_last.format(reason=kael_held, instead=instead),
        )
        self.choose(actor=self.wolf_ref, target="")
        Battle.objects.all().update(is_deleted=True)
        self.choose(actor=self.kael_ref)
        Battle.objects.all().update(is_deleted=False)
        read = self.read()
        self.assertEqual(read.actor, "")
        self.assertEqual(
            workbench.action_why_not(read), said.actor_unchosen.format(reason=kael_held)
        )


class SelectAfterActingTest(ResolveTestCase):
    def test_a_pairing_whose_attacker_has_acted_has_no_select_until_next_turn(self):
        """Chosen, the workbench could do nothing with it this turn (#582)."""
        self.strike(self.wolf_ref, self.kael_ref)
        (entry,) = self.read().pairings
        self.assertEqual(
            entry.select_why_not,
            words().workbench.actor_has_acted.format(
                name=self.wolf.display_name,
                next_actor=words().workbench.next_actor_button,
            ),
        )
        self.next_turn()
        (entry,) = self.read().pairings
        self.assertEqual(entry.select_why_not, "")


class TheTurnPassesOverThemTest(InABattleTestCase):
    def test_a_whole_turn_never_lands_on_them_and_ends_at_next_turn(self):
        """The stuck turn of issue #522: once Kael and the wolf have acted,
        nobody is left, though Mira has not acted."""
        self.strike(self.wolf_ref, self.kael_ref)
        self.assertEqual(self.read().actor, self.kael_ref)
        self.strike(self.kael_ref, self.wolf_ref)
        # The rolls for initiative still owed hold the turn open (#583).
        self.assertEqual(
            workbench.action_why_not(self.read()),
            words().workbench.actor_has_acted_owed.format(
                name="Kael", owed=words().workbench.initiative_still_owed
            ),
        )
        self.roll_initiative_as_shown()
        read = self.read()
        self.assertEqual(read.actor, self.kael_ref)
        self.assertEqual(read.next_actor, "")
        self.assertEqual(read.next_actor_why_not, words().workbench.next_actor_none)
        self.assertEqual(
            workbench.action_why_not(read),
            words().workbench.actor_has_acted_last.format(
                name="Kael", next_turn=words().combat_panel.next_turn_button
            ),
        )

    def test_with_the_draft_on_them_and_everyone_else_done_the_turn_is_over(self):
        """The workbench had moved on to Mira when the battle took her: with
        nobody left to act, the page points to Next turn. Those who have acted
        can still be chosen, for what uses no action, so where nobody is chosen
        yet it says why Mira is not."""
        Battle.objects.update(is_deleted=True)
        self.strike(self.wolf_ref, self.kael_ref)
        self.strike(self.kael_ref, self.wolf_ref)
        self.assertEqual(self.read().actor, self.mira_ref)
        self.roll_initiative_as_shown()
        Battle.objects.update(is_deleted=False)
        read = self.read()
        self.assertTrue(read.standing.is_over)
        # Named over the choices as one who could not act, and not again by them.
        self.assertEqual(
            [card.ref for card in read.standing.held_by_battles], [self.mira_ref]
        )
        self.assertEqual(read.in_battle, ())
        self.assertEqual((read.actor, read.next_actor), ("", ""))
        self.assertCountEqual(
            [choice.ref for choice in read.shown_actors],
            [self.kael_ref, self.wolf_ref],
        )
        held = words().workbench.actor_unchosen.format(reason=self.refusal_of("Mira"))
        self.assertEqual(workbench.action_why_not(read), held)
        self.assertEqual(read.target_why_not, held)


class NobodyLeftOutOfABattleTest(LiveBoard, WorkbenchPanelTestCase):
    def test_all_who_have_acted_held_since_are_said_with_no_fold(self):
        """Nobody is left to choose, so the page has no choices: it says which
        battle holds each of them, and how to free them."""
        ExpeditionFigure.objects.all().delete()
        for member in (self.kael, self.mira):
            set_stance(
                self.expedition.pk,
                self.game_master,
                member_ref(member.pk),
                DODGING,
                True,
            )
        bench = self.bench()
        self.assertIn('id="expedition-turn-over-change"', bench)
        for held in (self.kael, self.mira):
            self.on_a_live_board(held)
        bench = self.bench()
        self.assertNotIn('id="expedition-turn-over-change"', bench)
        for name in ("Kael", "Mira"):
            self.assertIn(f"{name} is in <a href=", bench)
        self.assertEqual(bench.count("expedition-in-battle"), 2)


class NobodyCanBeChosenTest(LiveBoard, ResolveTestCase):
    """The start of a turn, nobody having acted, with nobody who can."""

    def assert_turn_over(self) -> None:
        over = words().workbench.turn_over.format(
            next_turn=words().combat_panel.next_turn_button
        )
        read = self.read()
        self.assertTrue(read.actors)
        self.assertTrue(all(one.why_not for one in read.actors))
        for name in (
            "target_why_not",
            "options_why_not",
            "responses_why_not",
        ):
            with self.subTest(says=name):
                self.assertEqual(getattr(read, name), over)
        self.assertEqual(workbench.action_why_not(read), over)

    def test_with_the_whole_table_held_the_page_points_to_next_turn(self):
        self.on_a_live_board(self.kael, self.mira)
        self.expedition.figures.all().delete()
        self.assert_turn_over()

    def test_with_the_rest_fallen_it_does_too(self):
        self.on_a_live_board(self.kael, self.mira)
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        self.assert_turn_over()

    def test_an_empty_table_still_asks_for_an_actor(self):
        self.expedition.figures.all().delete()
        PartyMembership.objects.filter(party=self.party).delete()
        read = self.read()
        self.assertEqual(read.actors, ())
        self.assertEqual(read.target_why_not, words().workbench.choose_actor_first)


class UndoReturnsToOneNowHeldTest(LiveBoard, ResolveTestCase):
    """A miss, whose undo writes to nobody's record, taken back once a live
    battle holds one of the two: the workbench goes back to them, and reads
    the one held as not chosen until the battle lets them go."""

    def missed(self, actor: str, target: str) -> None:
        self.choose(actor=actor)
        read = self.choose(actor=actor, target=target)
        letter = self.the_attack(read).letter
        self.choose(actor=actor, target=target, letter=letter)
        self.choose(
            actor=actor,
            target=target,
            letter=letter,
            response=workbench.RESPONSE_NONE,
        )
        self.resolve_now(Named((self.hit() - 1,)))

    def test_the_target_reads_as_not_chosen_then_as_chosen_again(self):
        self.missed(self.wolf_ref, self.kael_ref)
        self.on_a_live_board(self.kael)
        self.undo_last()
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.wolf_ref, ""))
        self.assertEqual(
            workbench.action_why_not(read),
            words().workbench.target_unchosen.format(reason=self.refusal_of("Kael")),
        )
        Battle.objects.update(status=Battle.STATUS_FINISHED)
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.wolf_ref, self.kael_ref))

    def test_the_actor_does_too(self):
        self.missed(self.kael_ref, self.wolf_ref)
        self.on_a_live_board(self.kael)
        self.undo_last()
        read = self.read()
        self.assertEqual((read.actor, read.target), ("", ""))
        self.assertEqual(
            workbench.action_why_not(read),
            words().workbench.actor_unchosen.format(reason=self.refusal_of("Kael")),
        )
        Battle.objects.update(status=Battle.STATUS_FINISHED)
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.kael_ref, self.wolf_ref))


class DiceAlreadyHeldTest(LiveBoard, ResolveTestCase):
    def test_dice_held_the_old_way_keep_no_fighter_a_battle_has_taken(self):
        """They lock no choice, and the next press lets them go."""
        self.chosen()
        hold_the_old_way(self.expedition.pk, self.game_master, HeldDie(self.hit()))
        self.on_a_live_board(self.kael)
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.wolf_ref, ""))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.resolve_now()
        self.assertEqual(str(refused.exception), workbench.action_why_not(read))
        combat.let_go_of_old_dice(self.expedition.pk, self.game_master)
        self.assertFalse(Pairing.objects.exists())


class OneNumberTest(ResolveTestCase):
    def test_the_attack_s_option_reads_with_the_response_chosen(self):
        """The option, the priced line and the response say one number."""
        letter = self.chosen(DEFENDING)
        read = self.read()
        attack = next(one for one in read.options if one.letter == letter)
        assert read.exchange is not None
        self.assertTrue(attack.attack)
        said = words().combat_panel
        face = read.exchange.face
        self.assertIn(said.needs.format(face=face), attack.details)
        self.assertIn(attack.details, read.exchange.line)
        defend = next(one for one in read.responses if one.chosen)
        self.assertEqual(defend.needs, said.response_needs.format(face=face))
        none = next(
            one for one in read.responses if one.value == workbench.RESPONSE_NONE
        )
        self.assertNotEqual(none.needs, defend.needs)


class TheBattleOnThePageTest(LiveBoard, WorkbenchPanelTestCase):
    def setUp(self):
        super().setUp()
        self.mira_ref = member_ref(self.mira.pk)

    def test_the_lists_leave_them_out_and_the_battle_is_linked_beside_them(self):
        battle = self.on_a_live_board(self.mira)
        self.post(
            "workbench_choose", {**self.form(self.bench()), "actor": self.kael_ref}
        )
        bench = self.bench()
        for name in ("actor", "target"):
            with self.subTest(select=name):
                entries = found(rf'<select name="{name}".*?</select>', bench)
                self.assertNotIn(f'value="{self.mira_ref}"', entries)
                self.assertIn(
                    'aria-describedby="expedition-workbench-in-battle"', entries
                )
        notes = found(r'<div[^>]*id="expedition-workbench-in-battle".*?</div>', bench)
        self.assertIn(self.link_to(battle), notes)
        self.assertIn("Mira", notes)

    def test_every_place_names_every_battle_that_holds_them(self):
        """Issue #574: the party's row, a person's card, the combat card, the
        workbench's note and the row in Add a character."""
        person = self.a_person()
        assert person.character is not None
        fenon = create_character(self.game_master, name="Fenon")
        held_by = [
            self.on_a_live_board(self.mira, person.character, fenon, name=name)
            for name in ("The Ford & the Mill", "The Weir", "The Weir")
        ]
        said = words().party_panel.in_battles
        self.post(
            "workbench_choose", {**self.form(self.bench()), "actor": self.kael_ref}
        )
        content = self.content()
        notes = re.findall(
            r'<p class="expedition-saves-note expedition-in-battle">(.*?)</p>', content
        )
        for name, times in (
            # On the row, the combat card and beside the workbench's lists.
            (self.mira.name, 3),
            # On their own card, the combat card and beside the lists.
            (person.display_name, 3),
            # On the row of Add a character.
            (fenon.name, 1),
        ):
            with self.subTest(name=name):
                expected = fill_with_markup(
                    said,
                    name=name,
                    count=str(len(held_by)),
                    battles=listed_markup(
                        [mark_safe(self.link_to(battle)) for battle in held_by]
                    ),
                )
                self.assertEqual(notes.count(expected), times)

    def test_no_note_with_nobody_held(self):
        self.assertNotIn("expedition-in-battle", self.content())
        self.assertNotIn("expedition-workbench-in-battle", self.content())

    def test_the_party_card_and_the_combat_card_link_it(self):
        battle = self.on_a_live_board(self.mira)
        content = self.content()
        link = self.link_to(battle)
        self.assertIn(link, self.card(self.mira_ref, self.panel(content)))
        self.assertNotIn(link, self.card(self.kael_ref, self.panel(content)))
        rows = {
            pk: found(
                rf'<li class="expedition-member[^>]*data-character-id="{pk}".*?</li>',
                content,
            )
            for pk in (self.mira.pk, self.kael.pk)
        }
        self.assertIn(link, rows[self.mira.pk])
        self.assertNotIn(link, rows[self.kael.pk])

    def test_a_row_of_add_a_character_links_it_and_still_adds(self):
        fenon = create_character(self.game_master, name="Fenon")
        battle = self.on_a_live_board(fenon)
        for name, drawn in (
            ("the page", self.content()),
            (
                "the search",
                self.client.get(
                    self.url("addable_picker"), {"q": "Fenon"}
                ).content.decode(),
            ),
        ):
            with self.subTest(drawn=name):
                row = found(
                    r'<li class="party-addable-row"\s+data-filter-text="fenon .*?</li>',
                    drawn,
                )
                self.assertIn(self.link_to(battle), row)
                self.assertNotIn(" disabled", row)
        answer = self.post("party_add", {"character_id": str(fenon.pk)})
        self.assertEqual(answer.status_code, 200)
        self.assertTrue(
            PartyMembership.objects.filter(party=self.party, character=fenon).exists()
        )

    def fights_read(self) -> int:
        """How many queries for who stands on a live board one draw of the
        page makes, with nothing of its own to write: a page that throws a
        roll just fallen due reads them again under its lock, so the page is
        drawn once before."""
        self.content()
        with CaptureQueriesContext(connection) as captured:
            self.content()
        table = BattleCombatant._meta.db_table
        return sum(f'FROM "{table}"' in query["sql"] for query in captured)

    def test_a_page_reads_the_party_s_battles_once_whoever_is_in_it(self):
        """One query for everyone at the table and one for the rows of Add a
        character, however many fighters there are."""
        create_character(self.game_master, name="Fenon")
        self.on_a_live_board(self.mira)
        self.assertEqual(self.fights_read(), 2)
        for name in ("Arlen", "Bryn", "Corin"):
            PartyMembership.objects.create(
                party=self.party, character=create_character(self.player, name=name)
            )
        self.stand(3)
        self.assertEqual(self.fights_read(), 2)

    def test_a_choice_reads_them_once(self):
        self.on_a_live_board(self.mira)
        self.expedition.refresh_from_db()
        mark = workbench.reading(self.expedition, self.game_master).mark
        with CaptureQueriesContext(connection) as captured:
            workbench.choose(
                self.expedition.pk, self.game_master, mark, {"actor": self.kael_ref}
            )
        table = BattleCombatant._meta.db_table
        self.assertEqual(
            sum(f'FROM "{table}"' in query["sql"] for query in captured), 1
        )
