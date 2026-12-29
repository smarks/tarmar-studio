"""What the dashboard's services do, and for whom (issue #427)."""

import inspect
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from characters import services as character_services
from characters.models import Character
from characters.services import CharacterChangeError
from common.test_helpers import create_character
from encounters.generation import TERRAINS
from expeditions import (
    combat,
    damage_set,
    due,
    encounters,
    falls,
    new_character,
    person_tables,
    refine,
    resolve,
    services,
    undo,
    workbench,
)
from expeditions import days as day_count
from expeditions.dice import HeldDie
from expeditions.models import (
    KIND_DAYS,
    KIND_DEATH,
    KIND_ENDED,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_PARTY_CHOSEN,
    KIND_POOLS,
    KIND_RENAMED,
    KIND_REOPENED,
    KIND_REVIVE,
    KIND_STARTED,
    KIND_SURVIVAL_SAVE,
    MAX_DAYS_IN_WILDERNESS,
    NOTES_MAX_LENGTH,
    STARTING_TERRAIN,
    Expedition,
)
from expeditions.panels import PANEL_COMBAT, PANEL_LOG
from expeditions.payload_keys import PLACE, UNDO_KNOWS_IT
from expeditions.services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    PAYLOAD_CHARACTER,
    PAYLOAD_LAST_SAVE_AFTER,
    PAYLOAD_LAST_SAVE_BEFORE,
    PAYLOAD_SAVED,
    ExpeditionRefusal,
    MovedOn,
    NotAMember,
)
from expeditions.wording import words
from parties.models import Party, PartyMembership
from parties.refusal_words import refusal_words as parties_refusal_words

from .helpers import (
    NO_SAVE,
    ExpeditionTestCase,
    roll_member_save,
    start_over,
    survival_save_showing,
    with_fixed_wording,
)


class OnlyAGameMasterTest(ExpeditionTestCase):
    """Every service that changes anything refuses a player, whatever view
    did or did not gate the request before it."""

    def calls_as_the_player(self):
        """Every changing service but revive, called by the player, by name.

        Stands a monster first (``self.wolf``), for the calls that change one.
        """
        stranger = create_character(self.player, name="Stranger")
        (self.wolf,) = self.stand()
        page_shown = due.BenchShown(seen="", held=0, asked="", key="", shown="")
        roll_shown = due.RollShown(key="", total=3, shown="", asked="")
        return {
            "create_expedition": lambda: services.create_expedition(
                self.player, "Mine", None
            ),
            "choose_party": lambda: services.choose_party(
                self.expedition.pk, self.player, self.party.pk
            ),
            "end_expedition": lambda: services.end_expedition(
                self.expedition.pk, self.player
            ),
            "delete_expedition": lambda: services.delete_expedition(
                self.expedition.pk, self.player
            ),
            "restore_expedition": lambda: services.restore_expedition(
                self.expedition.pk, self.player
            ),
            "add_member": lambda: services.add_member(
                self.expedition.pk, self.player, stranger.pk
            ),
            "remove_member": lambda: services.remove_member(
                self.expedition.pk, self.player, self.kael.pk
            ),
            "set_member_pools": lambda: services.set_member_pools(
                self.expedition.pk, self.player, self.kael.pk, fatigue=1
            ),
            "mark_member_dead": lambda: services.mark_member_dead(
                self.expedition.pk, self.player, self.kael.pk, "a fall"
            ),
            "step_days": lambda: day_count.step_days(
                self.expedition.pk, self.player, 1, **self.shown()
            ),
            "set_days": lambda: day_count.set_days(
                self.expedition.pk, self.player, 3, **self.shown()
            ),
            "set_terrain": lambda: day_count.set_terrain(
                self.expedition.pk,
                self.player,
                TERRAINS[0],
                seen_terrain=self.shown_terrain(),
            ),
            "update_field": lambda: services.update_field(
                self.expedition.pk,
                self.player,
                services.FIELD_NOTES,
                "mine now",
                was="",
            ),
            "reopen_expedition": lambda: services.reopen_expedition(
                self.expedition.pk, self.player
            ),
            "roll_encounter": lambda: encounters.roll_encounter(
                self.expedition.pk, self.player, TERRAINS[0]
            ),
            "add_beasts": lambda: encounters.add_beasts(
                self.expedition.pk, self.player, count=1, name=self.wolf.species
            ),
            "add_random_beasts": lambda: encounters.add_random_beasts(
                self.expedition.pk, self.player, count=1
            ),
            "clear_encounter": lambda: encounters.clear_encounter(
                self.expedition.pk, self.player, self.wolf.encounter_id
            ),
            "rename_figure": lambda: encounters.rename_figure(
                self.expedition.pk, self.player, self.wolf.pk, "Mine"
            ),
            "set_figure_pools": lambda: encounters.set_figure_pools(
                self.expedition.pk, self.player, self.wolf.pk, fatigue=1
            ),
            "remove_figure": lambda: encounters.remove_figure(
                self.expedition.pk, self.player, self.wolf.pk
            ),
            "add_people": lambda: encounters.add_people(
                self.expedition.pk, self.player, calling="bandit", count=1
            ),
            "refine_figure": lambda: refine.refine_figure(
                self.expedition.pk, self.player, self.wolf.pk, {"stops": 9}
            ),
            "roll_person_tables": lambda: person_tables.roll_person_tables(
                self.expedition.pk, self.player, self.wolf.pk
            ),
            "unpair": lambda: combat.unpair(self.expedition.pk, self.player, 1),
            "set_stance": lambda: combat.set_stance(
                self.expedition.pk,
                self.player,
                combat.member_ref(self.kael.pk),
                "defending",
                True,
            ),
            "make_ready": lambda: combat.make_ready(
                self.expedition.pk, self.player, combat.member_ref(self.kael.pk), ""
            ),
            "next_turn": lambda: combat.next_turn(self.expedition.pk, self.player, 0),
            "end_turn": lambda: combat.end_turn(
                self.expedition.pk,
                self.player,
                0,
                workbench.turn_standing(self.expedition).mark,
            ),
            "accept_initiative": lambda: due.accept_initiative(
                self.expedition.pk, self.player, roll_shown
            ),
            "accept_all_initiative": lambda: due.accept_all_initiative(
                self.expedition.pk, self.player, [roll_shown]
            ),
            "take_the_others_initiative": lambda: due.take_the_others_initiative(
                self.expedition.pk, self.player
            ),
            "accept_save": lambda: due.accept_save(
                self.expedition.pk, self.player, roll_shown
            ),
            "accept_all_saves": lambda: due.accept_all_saves(
                self.expedition.pk, self.player, [roll_shown]
            ),
            "set_initiative": lambda: combat.set_initiative(
                self.expedition.pk, self.player, "", combat.member_ref(self.kael.pk), 9
            ),
            "end_combat": lambda: combat.end_combat(self.expedition.pk, self.player),
            "choose": lambda: workbench.choose(
                self.expedition.pk, self.player, "", {"actor": "member-1"}
            ),
            "next_actor": lambda: workbench.next_actor(
                self.expedition.pk, self.player, ""
            ),
            "hold_die": lambda: workbench.hold_die(
                self.expedition.pk, self.player, "", HeldDie(10), 0, ""
            ),
            "accept": lambda: due.accept(
                self.expedition.pk, self.player, page_shown, 10
            ),
            "accept_all": lambda: due.accept_all(
                self.expedition.pk, self.player, page_shown, 10
            ),
            "reroll": lambda: due.reroll(self.expedition.pk, self.player, "", ""),
            "take": lambda: due.take(self.expedition.pk, self.player, "", 10, ""),
            "ensure": lambda: due.ensure(self.expedition, self.player),
            "resolve_chosen": lambda: workbench.resolve_chosen(
                self.expedition.pk, self.player, "", 0, ""
            ),
            "set_damage": lambda: damage_set.set_damage(
                self.expedition.pk, self.player, 1, 1, 0, 0
            ),
            "create_character": lambda: new_character.create_character(
                self.expedition.pk, self.player
            ),
            "undo": lambda: undo.undo(self.expedition.pk, self.player, 1),
            "start_over": lambda: start_over(self.expedition.pk, self.player, 1),
            "mark_dead": lambda: falls.mark_dead(
                self.expedition.pk, self.player, "member-1", "a fall"
            ),
            "revive": lambda: falls.revive(self.expedition.pk, self.player, "member-1"),
        }

    def test_every_changing_service_refuses_a_player(self):
        calls = self.calls_as_the_player()
        kinds_before = self.kinds()
        for name, call in calls.items():
            with self.subTest(service=name), self.assertRaises(PermissionDenied):
                call()
        self.assertEqual(self.kinds(), kinds_before)
        self.wolf.refresh_from_db()
        self.assertEqual(self.wolf.display_name, self.wolf.species)
        self.assertEqual(self.wolf.fatigue_damage, 0)
        self.assertIsNone(self.encounter_of(self.wolf).cleared_at)
        self.assertEqual(self.expedition.figures.count(), 1)
        self.assertEqual(self.expedition.encounters.count(), 1)
        self.assertEqual(Expedition.objects.count(), 1)
        self.assertEqual(self.party.memberships.count(), 2)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.days_in_wilderness, 0)
        self.assertEqual(self.expedition.notes, "")

    def test_the_walk_holds_every_service_that_takes_an_actor(self):
        """A service added later is asked who is calling, or this fails: the
        services are found by their signatures, not listed from memory."""
        taking_an_actor = {
            name
            for module in (
                services,
                day_count,
                encounters,
                refine,
                person_tables,
                combat,
                resolve,
                undo,
                falls,
                new_character,
                workbench,
                due,
                damage_set,
            )
            for name, function in inspect.getmembers(module, inspect.isfunction)
            if function.__module__ == module.__name__
            and not name.startswith("_")
            and {"actor", "game_master"} & inspect.signature(function).parameters.keys()
        }
        # require_game_master is the gate itself and locked is what every
        # service holds the row with, asking the gate first; revive_member
        # has the test below to itself; member_rows only reads, for whoever
        # is looking. reading, bench_drawn and draft_of only read for a
        # player (bench_drawn has tests of its own, in test_due). begin_turn
        # and return_to are the end of a turn begun and of an undo.
        # save_for_character, make_accepted_save, close_fight, close_fights, clear_departed,
        # let_go_of_dice, resolve_action, resolve_own_action and settle are
        # parts of a change, each called by a service that has the row locked
        # and the gate behind it, and take the actor only to name whose
        # change it was; so are keep_initiative, leave_table, take_off_roster and
        # roll_encounter_on, which roll_encounter and a day's check call with
        # the row locked.
        elsewhere = {
            "require_game_master",
            "locked",
            "revive_member",
            "member_rows",
            "close_fight",
            "close_fights",
            "clear_departed",
            "let_go_of_dice",
            "reading",
            "bench_drawn",
            "draft_of",
            "begin_turn",
            "return_to",
            "resolve_action",
            "resolve_own_action",
            "settle",
            "save_for_character",
            "make_accepted_save",
            "take_off_roster",
            "leave_table",
            "keep_initiative",
            "roll_encounter_on",
        }
        self.assertEqual(taking_an_actor - elsewhere, set(self.calls_as_the_player()))

    def test_a_player_calling_revive_member_is_refused(self):
        """characters.services.revive asks nobody who is asking (the sheet's
        view makes that check), so this gate is the only one."""
        Character.objects.filter(pk=self.kael.pk).update(
            is_alive=False, death_cause="a fall"
        )

        with self.assertRaises(PermissionDenied):
            services.revive_member(self.expedition.pk, self.player, self.kael.pk)

        self.kael.refresh_from_db()
        self.assertFalse(self.kael.is_alive)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_an_admin_may_as_a_game_master_may(self):
        admin = self.create_admin(username="table-admin")
        services.set_member_pools(self.expedition.pk, admin, self.kael.pk, fatigue=5)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_POOLS])


class CreateTest(ExpeditionTestCase):
    def test_an_existing_party_is_taken_as_it_is(self):
        self.assertEqual(self.expedition.party, self.party)
        self.assertEqual(self.expedition.created_by, self.game_master)
        self.assertTrue(self.expedition.is_under_way)
        self.assertEqual(self.kinds(), [KIND_STARTED])
        self.assertEqual(Party.objects.count(), 1)

    def test_with_no_party_one_is_formed_under_the_expedition_s_name(self):
        expedition = services.create_expedition(self.game_master, "North Road", None)
        self.assertEqual(expedition.party.name, "North Road")
        self.assertEqual(expedition.party.owner, self.game_master)
        self.assertEqual(expedition.party.memberships.count(), 0)

    def test_a_disbanded_party_is_refused(self):
        self.party.is_deleted = True
        self.party.save()
        with self.assertRaises(ExpeditionRefusal):
            services.create_expedition(self.game_master, "Late", self.party)
        self.assertEqual(Expedition.objects.count(), 1)


class RosterTest(ExpeditionTestCase):
    def test_adding_writes_a_real_party_membership(self):
        tarn = create_character(self.player, name="Tarn")

        services.add_member(self.expedition.pk, self.game_master, tarn.pk)

        membership = self.party.memberships.get(character=tarn)
        self.assertEqual(membership.added_by, self.game_master)
        event = self.expedition.events.get(kind=KIND_MEMBER_ADDED)
        self.assertEqual(
            event.payload, {PAYLOAD_CHARACTER: tarn.pk, PLACE: membership.pk}
        )
        self.assertTrue(event.undoable)

    def test_adding_follows_the_party_page_s_rule(self):
        """An incomplete character cannot join a party (issue #571), here as
        on the party page, and neither can a deleted one."""
        unfinished = create_character(self.player, name="Unfinished", fatigue_roll=None)
        deleted = create_character(self.player, name="Gone", is_deleted=True)
        for character in (unfinished, deleted):
            with (
                self.subTest(name=character.name),
                self.assertRaises(Character.DoesNotExist),
            ):
                services.add_member(self.expedition.pk, self.game_master, character.pk)
        self.assertEqual(self.party.memberships.count(), 2)

    @with_fixed_wording
    def test_adding_a_member_twice_is_refused_by_name(self):
        with self.assertRaises(ExpeditionRefusal) as refused:
            services.add_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.assertEqual(str(refused.exception), "refusals.already_member Kael")
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_removing_deletes_the_party_membership(self):
        services.remove_member(self.expedition.pk, self.game_master, self.kael.pk)

        self.assertFalse(self.party.memberships.filter(character=self.kael).exists())
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_MEMBER_REMOVED])

    def test_removing_someone_who_is_not_a_member_is_not_found(self):
        stranger = create_character(self.player, name="Stranger")
        with self.assertRaises(NotAMember):
            services.remove_member(self.expedition.pk, self.game_master, stranger.pk)

    def test_a_soft_deleted_member_can_still_be_removed(self):
        Character.objects.filter(pk=self.kael.pk).update(is_deleted=True)
        services.remove_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.assertEqual(self.party.memberships.count(), 1)

    def test_with_no_party_there_is_nothing_to_add_to(self):
        self.party.delete()
        tarn = create_character(self.player, name="Tarn")
        with self.assertRaises(ExpeditionRefusal):
            services.add_member(self.expedition.pk, self.game_master, tarn.pk)


class MemberRowsTest(ExpeditionTestCase):
    def rows(self):
        self.expedition.refresh_from_db()
        return {
            row.character.name: row
            for row in services.member_rows(self.expedition, self.game_master)
        }

    def test_the_rows_are_the_party_s_roster_in_its_order(self):
        rows = services.member_rows(self.expedition, self.game_master)
        self.assertEqual([row.character.name for row in rows], ["Kael", "Mira"])

    def test_a_private_member_is_shown_in_full(self):
        """Every reader of the dashboard may read every character that was
        not deleted, private ones included: only a deleted one is name-only."""
        self.assertFalse(self.kael.is_public)
        row = self.rows()["Kael"]
        self.assertTrue(row.shown)
        self.assertTrue(row.has_pools)
        self.assertEqual(row.condition, self.kael.condition)

    def test_a_soft_deleted_member_is_name_only(self):
        Character.objects.filter(pk=self.kael.pk).update(is_deleted=True)
        row = self.rows()["Kael"]
        self.assertFalse(row.shown)
        self.assertFalse(row.has_pools)
        self.assertIsNone(row.condition)
        self.assertEqual(row.weapon_in_hand, "")

    def test_an_incomplete_member_has_a_row_and_no_pools(self):
        Character.objects.filter(pk=self.mira.pk).update(fatigue_roll=None)
        row = self.rows()["Mira"]
        self.assertTrue(row.shown)
        self.assertIsNone(row.condition)
        self.assertFalse(row.has_pools)
        self.assertEqual(self.saves_shown(), {})

    def test_the_figures_are_the_record_s_own_for_each_state(self):
        fatigue, body = self.fatigue, self.body
        states = {
            "unhurt": {},
            "hurt": {"fatigue_damage": fatigue // 2 + 1},
            "unconscious": {"fatigue_damage": fatigue},
            "dying": {"fatigue_damage": fatigue * 2, "body_damage": body},
            "dead": {"is_alive": False, "death_cause": "a fall"},
        }
        for state, fields in states.items():
            with self.subTest(state=state):
                unhurt = {"fatigue_damage": 0, "body_damage": 0, "is_alive": True}
                Character.objects.filter(pk=self.kael.pk).update(**{**unhurt, **fields})
                row = self.rows()["Kael"]
                record = Character.objects.get(pk=self.kael.pk).condition
                self.assertEqual(row.condition, record)
                self.assertEqual(
                    list(self.saves_shown()),
                    [combat.member_ref(self.kael.pk)] * (state == "dying"),
                )

    def test_the_weapon_in_hand_is_the_sheet_s(self):
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": "broadsword", "quantity": 1}]
        )
        kael = Character.objects.get(pk=self.kael.pk)
        in_hand = kael.weapon_in_hand_index
        assert in_hand is not None
        row = self.rows()["Kael"]
        self.assertEqual(row.weapon_in_hand, kael.equipment_rows[in_hand].name)
        self.assertEqual(self.rows()["Mira"].weapon_in_hand, "")

    def test_a_member_removed_on_the_party_page_is_simply_gone(self):
        self.party.memberships.filter(character=self.kael).delete()
        self.assertEqual(list(self.rows()), ["Mira"])
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_disbanded_party_and_a_deleted_one_leave_no_rows_and_no_error(self):
        self.party.is_deleted = True
        self.party.save()
        self.assertEqual(self.rows(), {})
        self.assertIsNone(services.live_party(self.expedition))

        self.party.delete()
        self.assertEqual(self.rows(), {})
        self.assertIsNone(self.expedition.party)
        self.assertEqual(self.kinds(), [KIND_STARTED])


class PoolsTest(ExpeditionTestCase):
    def test_a_pool_set_writes_the_record_its_history_and_one_event(self):
        target = self.fatigue - 9
        history_before = len(self.kael.history)

        event = services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=target
        )

        self.kael.refresh_from_db()
        self.assertEqual(self.kael.current_fatigue, target)
        self.assertEqual(len(self.kael.history), history_before + 1)
        self.assertEqual(self.kael.history[-1]["by"], self.game_master.username)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_POOLS])
        self.assertTrue(event.undoable)
        self.assertEqual(
            event.payload,
            {
                PAYLOAD_CHARACTER: self.kael.pk,
                PAYLOAD_BEFORE: {"fatigue_damage": 0, "body_damage": 0},
                PAYLOAD_AFTER: {"fatigue_damage": 9, "body_damage": 0},
                PAYLOAD_LAST_SAVE_BEFORE: NO_SAVE,
                PAYLOAD_LAST_SAVE_AFTER: NO_SAVE,
            },
        )

    def test_before_is_read_from_the_row_the_change_has_locked(self):
        """Another writer wounds Kael after the dashboard has fetched him and
        before the change locks his row. ``before`` must be what the locked
        row held, or an undo would hand back pools that were never his."""
        fetch = services.member_character

        def fetched_then_wounded_elsewhere(expedition, character_id):
            character = fetch(expedition, character_id)
            Character.objects.filter(pk=character_id).update(fatigue_damage=5)
            return character

        with patch.object(services, "member_character", fetched_then_wounded_elsewhere):
            event = services.set_member_pools(
                self.expedition.pk,
                self.game_master,
                self.kael.pk,
                fatigue=self.fatigue - 9,
            )

        self.assertEqual(
            event.payload[PAYLOAD_BEFORE], {"fatigue_damage": 5, "body_damage": 0}
        )
        self.assertEqual(
            event.payload[PAYLOAD_AFTER], {"fatigue_damage": 9, "body_damage": 0}
        )

    def test_the_line_carries_the_record_s_own_note(self):
        event = services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, body=self.body - 2
        )
        self.kael.refresh_from_db()
        self.assertEqual(
            event.message,
            words().log.pools.format(name="Kael", note=self.kael.history[-1]["new"]),
        )

    def test_the_record_s_refusal_changes_nothing_and_writes_no_line(self):
        with self.assertRaises(CharacterChangeError):
            services.set_member_pools(
                self.expedition.pk,
                self.game_master,
                self.kael.pk,
                fatigue=self.fatigue + 1,
            )
        self.kael.refresh_from_db()
        self.assertEqual(self.kael.fatigue_damage, 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])


class NotThisExpeditionsMemberTest(ExpeditionTestCase):
    """The four row services reach only current members of this party."""

    def setUp(self):
        super().setUp()
        other_party = Party.objects.create(name="The Others", owner=self.player)
        self.theirs = create_character(self.player, name="Theirs")
        PartyMembership.objects.create(party=other_party, character=self.theirs)
        self.other = services.create_expedition(
            self.game_master, "Elsewhere", other_party
        )
        self.stranger = create_character(self.player, name="Stranger")

    def row_services(self, expedition, character):
        return {
            "set_member_pools": lambda: services.set_member_pools(
                expedition.pk, self.game_master, character.pk, fatigue=1
            ),
            "mark_member_dead": lambda: services.mark_member_dead(
                expedition.pk, self.game_master, character.pk, "a fall"
            ),
            "revive_member": lambda: services.revive_member(
                expedition.pk, self.game_master, character.pk
            ),
        }

    def test_another_expedition_s_member_and_a_stranger_are_not_found(self):
        for character in (self.theirs, self.stranger):
            for name, call in self.row_services(self.expedition, character).items():
                with (
                    self.subTest(service=name, character=character.name),
                    self.assertRaises(NotAMember),
                ):
                    call()
        for character in (self.theirs, self.stranger):
            character.refresh_from_db()
            self.assertEqual(character.fatigue_damage, 0)
            self.assertTrue(character.is_alive)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_member_who_left_and_one_soft_deleted_are_not_found(self):
        self.party.memberships.filter(character=self.kael).delete()
        Character.objects.filter(pk=self.mira.pk).update(is_deleted=True)
        for character in (self.kael, self.mira):
            for name, call in self.row_services(self.expedition, character).items():
                with (
                    self.subTest(service=name, character=character.name),
                    self.assertRaises(NotAMember),
                ):
                    call()

    def test_a_disbanded_party_has_no_members_to_reach(self):
        self.party.is_deleted = True
        self.party.save()
        with self.assertRaises(NotAMember):
            services.set_member_pools(
                self.expedition.pk, self.game_master, self.kael.pk, fatigue=1
            )


class SaveDeathAndReviveTest(ExpeditionTestCase):
    def roll_save_showing(self, *faces):
        """Roll Kael's survival save, dying, with the dice showing ``faces``."""
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2
        )
        with survival_save_showing(*faces):
            event = roll_member_save(self.expedition.pk, self.game_master, self.kael.pk)
        self.kael.refresh_from_db()
        return event

    def save_line(self):
        """The save's own line in Kael's history, as the record wrote it."""
        return next(
            entry["new"]
            for entry in reversed(self.kael.history)
            if entry["field"] == character_services.SURVIVAL_SAVE_FIELD
        )

    def test_a_save_made_is_the_record_s_one_roll_and_its_line(self):
        event = self.roll_save_showing(1, 1, 1)

        self.assertTrue(self.kael.is_alive)
        self.assertTrue(self.kael.last_survival_save_pools)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_SURVIVAL_SAVE])
        # Made, it can be taken back; and the line keeps what it left on the
        # record and what was there before.
        self.assertTrue(event.undoable)
        self.assertTrue(event.payload[PAYLOAD_SAVED])
        self.assertEqual(event.payload[PAYLOAD_BEFORE], "")
        self.assertEqual(
            event.payload[PAYLOAD_AFTER], self.kael.last_survival_save_pools
        )
        self.assertEqual(
            event.message,
            words().log.survival_save.format(name="Kael", note=self.save_line()),
        )

    def test_a_save_failed_kills_and_the_line_says_so(self):
        event = self.roll_save_showing(6, 6, 6)

        self.assertFalse(self.kael.is_alive)
        self.assertEqual(
            event.message,
            words().log.survival_save.format(name="Kael", note=self.save_line()),
        )
        # Failed, it is a death: written so that an older release, after a
        # rollback, does not try to undo it.
        self.assertFalse(event.undoable)
        self.assertFalse(event.payload[PAYLOAD_SAVED])

    def test_no_save_is_made_for_someone_who_is_not_dying(self):
        with self.assertRaises(MovedOn):
            roll_member_save(self.expedition.pk, self.game_master, self.kael.pk)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_marking_dead_records_the_cause_and_a_line(self):
        event = services.mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, "  a fall  "
        )
        self.kael.refresh_from_db()
        self.assertFalse(self.kael.is_alive)
        self.assertEqual(self.kael.death_cause, "a fall")
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DEATH])
        self.assertFalse(event.undoable)

    def test_a_death_needs_a_cause(self):
        with self.assertRaises(ExpeditionRefusal):
            services.mark_member_dead(
                self.expedition.pk, self.game_master, self.kael.pk, "   "
            )
        self.kael.refresh_from_db()
        self.assertTrue(self.kael.is_alive)

    def test_revive_brings_a_dead_member_back_and_writes_a_line(self):
        services.mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, "a fall"
        )
        event = services.revive_member(
            self.expedition.pk, self.game_master, self.kael.pk
        )
        self.kael.refresh_from_db()
        self.assertTrue(self.kael.is_alive)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DEATH, KIND_REVIVE])
        self.assertFalse(event.undoable)

    def test_the_living_are_not_revived(self):
        with self.assertRaises(CharacterChangeError):
            services.revive_member(self.expedition.pk, self.game_master, self.kael.pk)


class LifecycleTest(ExpeditionTestCase):
    def test_an_ended_expedition_takes_no_more_changes(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()
        self.assertFalse(self.expedition.is_under_way)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_ENDED])

        tarn = create_character(self.player, name="Tarn")
        changes = (
            lambda: services.add_member(self.expedition.pk, self.game_master, tarn.pk),
            lambda: services.remove_member(
                self.expedition.pk, self.game_master, self.kael.pk
            ),
            lambda: services.set_member_pools(
                self.expedition.pk, self.game_master, self.kael.pk, fatigue=1
            ),
            lambda: services.mark_member_dead(
                self.expedition.pk, self.game_master, self.kael.pk, "a fall"
            ),
            lambda: services.end_expedition(self.expedition.pk, self.game_master),
            lambda: day_count.set_terrain(
                self.expedition.pk,
                self.game_master,
                TERRAINS[0],
                seen_terrain=self.shown_terrain(),
            ),
        )
        for change in changes:
            with self.assertRaises(ExpeditionRefusal):
                change()
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_ENDED])
        self.assertEqual(self.party.memberships.count(), 2)

    def test_delete_is_soft_and_restore_puts_it_back(self):
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()
        self.assertTrue(self.expedition.is_deleted)
        self.assertIsNotNone(self.expedition.deleted_at)
        with self.assertRaises(Expedition.DoesNotExist):
            services.set_member_pools(
                self.expedition.pk, self.game_master, self.kael.pk, fatigue=1
            )

        services.restore_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()
        self.assertFalse(self.expedition.is_deleted)
        self.assertIsNone(self.expedition.deleted_at)
        self.assertEqual(self.party.memberships.count(), 2)

    def test_an_ended_expedition_can_still_be_deleted(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()
        self.assertTrue(self.expedition.is_deleted)

    def test_another_party_is_chosen_when_the_first_is_gone(self):
        self.party.delete()
        others = Party.objects.create(name="The Others", owner=self.player)

        services.choose_party(self.expedition.pk, self.game_master, others.pk)

        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.party, others)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_PARTY_CHOSEN])

    def test_a_disbanded_party_cannot_be_chosen(self):
        self.party.delete()
        others = Party.objects.create(
            name="The Others", owner=self.player, is_deleted=True
        )
        with self.assertRaises(ExpeditionRefusal):
            services.choose_party(self.expedition.pk, self.game_master, others.pk)
        self.expedition.refresh_from_db()
        self.assertIsNone(self.expedition.party)

    @with_fixed_wording
    def test_a_party_that_stands_or_is_only_disbanded_is_not_replaced(self):
        others = Party.objects.create(name="The Others", owner=self.player)
        for disbanded in (False, True):
            Party.objects.filter(pk=self.party.pk).update(is_deleted=disbanded)
            with self.subTest(disbanded=disbanded):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    services.choose_party(
                        self.expedition.pk, self.game_master, others.pk
                    )
                self.assertEqual(str(refused.exception), "refusals.has_party")
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.party, self.party)
        self.assertEqual(self.kinds(), [KIND_STARTED])


class DaysTest(ExpeditionTestCase):
    """The day count: a plain tally, each change one line in the log."""

    def days(self) -> int:
        self.expedition.refresh_from_db()
        return self.expedition.days_in_wilderness

    def out_of_range(self) -> str:
        return words().refusals.days_out_of_range.format(maximum=MAX_DAYS_IN_WILDERNESS)

    def test_an_expedition_starts_at_no_days(self):
        self.assertEqual(self.days(), 0)

    def test_what_a_page_saw_is_the_same_kind_of_thing_and_the_same_value(self):
        refuse = services.refuse_unless_seen
        redraw = (PANEL_COMBAT, PANEL_LOG)
        for seen, showing in ((0, 0), (3, 3), ("", ""), ("front,,0", "front,,0")):
            with self.subTest(seen=seen):
                refuse(seen, showing, "moved on", redraw)
        for seen, showing in (
            (1, 2),
            (True, 1),
            (False, 0),
            (1.0, 1),
            ("1", 1),
            (1, "1"),
            ([1], 1),
            ("a", "b"),
        ):
            with (
                self.subTest(seen=seen, showing=showing),
                self.assertRaises(services.MovedOn) as refused,
            ):
                refuse(seen, showing, "moved on", redraw)
            # The refusal's words, and the panels its answer draws again.
            self.assertEqual(str(refused.exception), "moved on")
            self.assertEqual(refused.exception.panels, redraw)
        # A page that said nothing is refused in a sentence of its own, and
        # as no page gone stale: nothing is drawn again for it.
        for showing in (0, ""):
            with self.assertRaises(ExpeditionRefusal) as refused:
                refuse(None, showing, "moved on", redraw)
            self.assertNotIsInstance(refused.exception, services.MovedOn)
            self.assertEqual(str(refused.exception), words().refusals.nothing_seen)

    def test_a_caller_may_have_its_own_kind_of_moved_on(self):
        class Theirs(services.MovedOn):
            pass

        with self.assertRaises(Theirs) as refused:
            services.refuse_unless_seen(1, 2, "theirs", (PANEL_LOG,), refusal=Theirs)
        self.assertEqual(refused.exception.panels, (PANEL_LOG,))

    def test_a_day_more_and_a_count_set_lower_each_write_one_line(self):
        more = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        self.assertEqual(self.days(), 1)
        again = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        self.assertEqual(self.days(), 2)
        fewer = day_count.set_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        assert fewer is not None
        self.assertEqual(self.days(), 1)

        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS, KIND_DAYS, KIND_DAYS])
        self.assertEqual(
            [event.payload for event in (more, again, fewer)],
            [
                {PAYLOAD_BEFORE: 0, PAYLOAD_AFTER: 1},
                {PAYLOAD_BEFORE: 1, PAYLOAD_AFTER: 2},
                {PAYLOAD_BEFORE: 2, PAYLOAD_AFTER: 1},
            ],
        )
        self.assertEqual(more.created_by, self.game_master)
        self.assertTrue(more.undoable)

    @with_fixed_wording
    def test_the_line_is_the_log_s_own_sentence_filled_with_the_counts(self):
        day_count.set_days(self.expedition.pk, self.game_master, 4, **self.shown())
        event = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        self.assertEqual(event.message, words().log.days.format(before=4, after=5))
        self.assertIn("4", event.message)
        self.assertIn("5", event.message)

    def test_the_count_never_goes_below_none(self):
        with self.assertRaises(ExpeditionRefusal) as refused:
            day_count.set_days(self.expedition.pk, self.game_master, -1, **self.shown())
        self.assertEqual(str(refused.exception), self.out_of_range())
        self.assertEqual(self.days(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_count_stops_at_the_most_it_holds(self):
        day_count.set_days(
            self.expedition.pk,
            self.game_master,
            MAX_DAYS_IN_WILDERNESS,
            **self.shown(),
        )
        for call in (
            lambda: day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            ),
            lambda: day_count.set_days(
                self.expedition.pk,
                self.game_master,
                MAX_DAYS_IN_WILDERNESS + 1,
                **self.shown(),
            ),
        ):
            with self.assertRaises(ExpeditionRefusal) as refused:
                call()
            self.assertEqual(str(refused.exception), self.out_of_range())
        self.assertEqual(self.days(), MAX_DAYS_IN_WILDERNESS)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS])

    def write_past_the_service(self, count: int) -> None:
        """Write a count straight to the row, as no service does."""
        with transaction.atomic():
            Expedition.objects.filter(pk=self.expedition.pk).update(
                days_in_wilderness=count
            )

    def test_the_database_refuses_a_count_past_the_most_whoever_writes_it(self):
        """The check constraint, not the service: a writer that went round
        the service is refused by the table itself."""
        with self.assertRaises(IntegrityError) as refused:
            self.write_past_the_service(MAX_DAYS_IN_WILDERNESS + 1)
        self.assertIn("expedition_days_within_the_most_counted", str(refused.exception))
        self.assertEqual(self.days(), 0)
        # The most itself is a count the table holds.
        self.write_past_the_service(MAX_DAYS_IN_WILDERNESS)
        self.assertEqual(self.days(), MAX_DAYS_IN_WILDERNESS)

    def test_the_database_refuses_a_count_below_none_whoever_writes_it(self):
        with self.assertRaises(IntegrityError):
            self.write_past_the_service(-1)
        self.assertEqual(self.days(), 0)

    def test_a_row_written_without_the_new_columns_gets_their_defaults(self):
        """During a deploy the release still serving inserts rows that name
        neither column; the database fills both (``db_default``), so its
        insert is not refused."""
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO expeditions_expedition "
                "(name, is_deleted, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s)",
                ["Written by the old release", False, timezone.now(), timezone.now()],
            )
        written = Expedition.objects.get(name="Written by the old release")
        self.assertEqual(written.days_in_wilderness, 0)
        self.assertEqual(written.notes, "")
        # An insert that names no terrain is out on the plains (#490).
        self.assertEqual(written.terrain, STARTING_TERRAIN)

    def test_a_step_is_one_day_more_and_nothing_else(self):
        """No day fewer: Undo takes back a day added by mistake, and the
        count can be set lower outright."""
        for step in (0, 2, -1, -2, 7):
            with self.subTest(step=step), self.assertRaises(ExpeditionRefusal) as no:
                day_count.step_days(
                    self.expedition.pk,
                    self.game_master,
                    step,
                    **self.shown(),
                )
            self.assertEqual(str(no.exception), words().day_encounters.step_unknown)
        self.assertEqual(self.days(), 0)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_count_set_outright_is_one_line(self):
        event = day_count.set_days(
            self.expedition.pk, self.game_master, 12, **self.shown()
        )
        assert event is not None
        self.assertEqual(self.days(), 12)
        self.assertEqual(event.kind, KIND_DAYS)
        self.assertEqual(event.payload, {PAYLOAD_BEFORE: 0, PAYLOAD_AFTER: 12})
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS])

    def test_setting_the_count_to_what_it_is_is_no_fault_and_writes_nothing(self):
        day_count.set_days(self.expedition.pk, self.game_master, 3, **self.shown())
        self.expedition.refresh_from_db()
        updated = self.expedition.updated_at

        self.assertIsNone(
            day_count.set_days(self.expedition.pk, self.game_master, 3, **self.shown())
        )

        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_DAYS])
        self.assertEqual(self.days(), 3)
        self.assertEqual(self.expedition.updated_at, updated)

    def test_a_step_is_taken_from_the_count_the_row_holds(self):
        """Not from a count read earlier: another dashboard's day is kept."""
        Expedition.objects.filter(pk=self.expedition.pk).update(days_in_wilderness=6)
        event = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        self.assertEqual(event.payload, {PAYLOAD_BEFORE: 6, PAYLOAD_AFTER: 7})
        self.assertEqual(self.days(), 7)

    def test_an_ended_expedition_s_count_stands(self):
        day_count.set_days(self.expedition.pk, self.game_master, 2, **self.shown())
        services.end_expedition(self.expedition.pk, self.game_master)
        for call in (
            lambda: day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            ),
            lambda: day_count.set_days(
                self.expedition.pk, self.game_master, 9, **self.shown()
            ),
        ):
            with self.assertRaises(ExpeditionRefusal) as refused:
                call()
            self.assertEqual(str(refused.exception), words().refusals.ended)
        self.assertEqual(self.days(), 2)

    def test_a_deleted_expedition_has_no_count_to_change(self):
        services.delete_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(Expedition.DoesNotExist):
            day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        with self.assertRaises(Expedition.DoesNotExist):
            day_count.set_days(self.expedition.pk, self.game_master, 1, **self.shown())

    def test_the_count_is_this_expedition_s_alone(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        other.refresh_from_db()
        self.assertEqual(other.days_in_wilderness, 0)
        self.assertEqual(self.kinds(other), [KIND_STARTED])


class FieldsTest(ExpeditionTestCase):
    """The name and the notes, each saved when its box is left."""

    def saved(
        self, field: str, value: str, *, was: str | None = None
    ) -> services.FieldSaved:
        """Save a field from a page that shows what the record holds, unless
        ``was`` says the page's box started from something else."""
        started_from = (
            was if was is not None else str(getattr(self.stored(), field, ""))
        )
        return services.update_field(
            self.expedition.pk, self.game_master, field, value, was=started_from
        )

    def stored(self) -> Expedition:
        self.expedition.refresh_from_db()
        return self.expedition

    def test_the_notes_are_stored_and_write_no_line(self):
        saved = self.saved(
            services.FIELD_NOTES, "The ford is out.\nGo round by the mill."
        )
        self.assertEqual(saved.value, "The ford is out.\nGo round by the mill.")
        self.assertIsNone(saved.event)
        self.assertEqual(self.stored().notes, saved.value)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_the_notes_are_kept_as_they_were_typed(self):
        """Not trimmed: a first line left blank and a space at the end are
        the Game Master's to keep, and the value answered is the one stored."""
        typed = "\n  two wolves at dusk \n"
        saved = self.saved(services.FIELD_NOTES, typed)
        self.assertEqual(saved.value, typed)
        self.assertEqual(self.stored().notes, typed)

    def test_line_breaks_are_stored_as_a_page_s_box_writes_them(self):
        """Whatever a client sent, so the text always matches what a page
        later says its box started from."""
        saved = self.saved(services.FIELD_NOTES, "one\r\ntwo\rthree\nfour")
        self.assertEqual(saved.value, "one\ntwo\nthree\nfour")
        self.assertEqual(self.stored().notes, "one\ntwo\nthree\nfour")
        # And a page that sends them the other way is not taken for stale.
        again = self.saved(
            services.FIELD_NOTES, "five", was="one\r\ntwo\r\nthree\r\nfour"
        )
        self.assertEqual(again.value, "five")

    def test_notes_saved_with_a_form_s_own_line_breaks_can_still_be_saved_over(self):
        """The admin stores a text area's line breaks as \\r\\n. The page's
        box holds them as \\n, so that is what its save says it started
        from; the record's side is read the same way, or the dashboard could
        never save those notes again."""
        Expedition.objects.filter(pk=self.expedition.pk).update(
            notes="saved in the admin\r\nwith its line breaks\r\n"
        )
        as_the_box_holds_it = "saved in the admin\nwith its line breaks\n"

        saved = self.saved(
            services.FIELD_NOTES, "and added to here", was=as_the_box_holds_it
        )

        self.assertEqual(saved.value, "and added to here")
        self.assertEqual(self.stored().notes, "and added to here")
        # A box that started from something else is still refused.
        Expedition.objects.filter(pk=self.expedition.pk).update(notes="one\r\ntwo")
        with self.assertRaises(ExpeditionRefusal):
            self.saved(services.FIELD_NOTES, "x", was="one two")

    def test_a_page_gone_stale_cannot_write_over_newer_notes(self):
        """Two tabs: the second saves first, and the first, still showing
        the old text, is refused in words and changes nothing."""
        opened_with = self.stored().notes
        self.saved(services.FIELD_NOTES, "written in the other tab")
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.saved(services.FIELD_NOTES, "written in this one", was=opened_with)
        self.assertEqual(str(refused.exception), words().refusals.changed_elsewhere)
        self.assertEqual(self.stored().notes, "written in the other tab")
        # Reloaded, the page shows the newer text and saves over it.
        self.saved(
            services.FIELD_NOTES,
            "written in the other tab, and this",
            was="written in the other tab",
        )
        self.assertEqual(self.stored().notes, "written in the other tab, and this")

    def test_a_page_gone_stale_cannot_rename_over_a_newer_name(self):
        self.saved(services.FIELD_NAME, "Over the Pass")
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.saved(services.FIELD_NAME, "Home Again", was="Into the Hills")
        self.assertEqual(str(refused.exception), words().refusals.changed_elsewhere)
        self.assertEqual(self.stored().name, "Over the Pass")
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_RENAMED])

    def test_what_a_box_started_from_is_compared_to_the_character(self):
        self.saved(services.FIELD_NOTES, "wolves ")
        for near_miss in ("wolves", " wolves ", "Wolves ", ""):
            with self.subTest(was=near_miss), self.assertRaises(ExpeditionRefusal):
                self.saved(services.FIELD_NOTES, "x", was=near_miss)
        self.assertEqual(self.stored().notes, "wolves ")

    def test_the_notes_may_be_emptied(self):
        self.saved(services.FIELD_NOTES, "something")
        self.assertEqual(self.saved(services.FIELD_NOTES, "").value, "")
        self.assertEqual(self.stored().notes, "")

    def test_the_notes_hold_their_limit_and_no_more(self):
        full = "n" * NOTES_MAX_LENGTH
        self.assertEqual(self.saved(services.FIELD_NOTES, full).value, full)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.saved(services.FIELD_NOTES, full + "n")
        self.assertEqual(
            str(refused.exception),
            words().refusals.notes_too_long.format(maximum=NOTES_MAX_LENGTH),
        )
        self.assertEqual(self.stored().notes, full)

    def test_a_rename_is_stored_and_written_in_the_log(self):
        saved = self.saved(services.FIELD_NAME, "  Over the Pass ")
        self.assertEqual(saved.value, "Over the Pass")
        self.assertEqual(self.stored().name, "Over the Pass")
        event = saved.event
        assert event is not None
        self.assertEqual(event.kind, KIND_RENAMED)
        self.assertEqual(
            event.payload,
            {
                PAYLOAD_BEFORE: "Into the Hills",
                PAYLOAD_AFTER: "Over the Pass",
                UNDO_KNOWS_IT: True,
            },
        )
        self.assertEqual(
            event.message,
            words().log.renamed.format(before="Into the Hills", after="Over the Pass"),
        )
        self.assertTrue(event.undoable)
        self.assertEqual(event.created_by, self.game_master)
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_RENAMED])

    def test_a_name_saved_as_it_was_writes_no_line(self):
        saved = self.saved(services.FIELD_NAME, "Into the Hills ")
        self.assertEqual(saved.value, "Into the Hills")
        self.assertIsNone(saved.event)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_a_rename_is_the_expedition_s_and_not_its_party_s(self):
        self.saved(services.FIELD_NAME, "Over the Pass")
        self.party.refresh_from_db()
        self.assertEqual(self.party.name, "The Grey Company")

    def test_a_name_is_refused_in_the_configured_words(self):
        longest = Expedition._meta.get_field("name").max_length
        assert longest is not None
        said = words().refusals
        cases = {
            "": said.name_required,
            "   ": said.name_required,
            "n" * (longest + 1): said.name_too_long.format(maximum=longest),
            "Into\nthe Hills": said.name_one_line,
            "Into\r\nthe Hills": said.name_one_line,
            "Into the\tHills": said.name_one_line,
            "Into the Hills\u2028Again": said.name_one_line,
        }
        for name, refusal in cases.items():
            with (
                self.subTest(name=name[:9]),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.saved(services.FIELD_NAME, name)
            self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.stored().name, "Into the Hills")
        self.assertEqual(self.kinds(), [KIND_STARTED])
        self.assertEqual(
            self.saved(services.FIELD_NAME, "n" * longest).value, "n" * longest
        )

    def test_saving_one_field_leaves_the_other_as_it_was(self):
        self.saved(services.FIELD_NOTES, "kept")
        self.saved(services.FIELD_NAME, "Over the Pass")
        self.assertEqual(self.stored().notes, "kept")
        self.saved(services.FIELD_NOTES, "changed")
        self.assertEqual(self.stored().name, "Over the Pass")

    def test_no_other_field_is_saved_this_way(self):
        refused_in = parties_refusal_words().views.field_not_editable
        for field in (
            "days_in_wilderness",
            "is_deleted",
            "ended_at",
            "party",
            "created_by",
            "pk",
            "",
        ):
            with self.subTest(field=field), self.assertRaises(ExpeditionRefusal) as no:
                self.saved(field, "1")
            self.assertEqual(str(no.exception), refused_in)
        stored = self.stored()
        self.assertEqual(stored.days_in_wilderness, 0)
        self.assertFalse(stored.is_deleted)
        self.assertTrue(stored.is_under_way)
        self.assertEqual(stored.party, self.party)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_an_ended_expedition_keeps_its_name_and_notes(self):
        self.saved(services.FIELD_NOTES, "as it ended")
        services.end_expedition(self.expedition.pk, self.game_master)
        for field in services.EDITABLE_FIELDS:
            with self.subTest(field=field), self.assertRaises(ExpeditionRefusal) as no:
                self.saved(field, "later")
            self.assertEqual(str(no.exception), words().refusals.ended)
        stored = self.stored()
        self.assertEqual((stored.name, stored.notes), ("Into the Hills", "as it ended"))

    def test_a_deleted_expedition_has_nothing_to_save(self):
        services.delete_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(Expedition.DoesNotExist):
            self.saved(services.FIELD_NOTES, "x")


class ReopenTest(ExpeditionTestCase):
    """The way back from End."""

    def test_an_ended_expedition_is_reopened_and_takes_changes_again(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        event = services.reopen_expedition(self.expedition.pk, self.game_master)

        self.expedition.refresh_from_db()
        self.assertTrue(self.expedition.is_under_way)
        self.assertIsNone(self.expedition.ended_at)
        self.assertEqual(event.kind, KIND_REOPENED)
        self.assertEqual(event.message, words().log.reopened)
        self.assertEqual(event.created_by, self.game_master)
        self.assertFalse(event.undoable)
        # The log keeps the end and gains the reopening.
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_ENDED, KIND_REOPENED])
        # And marks it undone, as any line taken back is.
        self.assertIsNotNone(self.expedition.events.get(kind=KIND_ENDED).undone_at)
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=5
        )

    def test_until_then_it_stays_sealed(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(ExpeditionRefusal):
            day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())

    def test_an_expedition_under_way_is_not_reopened(self):
        with self.assertRaises(ExpeditionRefusal) as refused:
            services.reopen_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(str(refused.exception), words().refusals.not_ended)
        self.assertEqual(self.kinds(), [KIND_STARTED])

    def test_it_may_be_ended_and_reopened_again(self):
        for _again in range(2):
            services.end_expedition(self.expedition.pk, self.game_master)
            services.reopen_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(
            self.kinds(),
            [KIND_STARTED, KIND_ENDED, KIND_REOPENED, KIND_ENDED, KIND_REOPENED],
        )

    def test_a_deleted_expedition_is_restored_first(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        services.delete_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(Expedition.DoesNotExist):
            services.reopen_expedition(self.expedition.pk, self.game_master)
        services.restore_expedition(self.expedition.pk, self.game_master)
        services.reopen_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()
        self.assertTrue(self.expedition.is_under_way)

    def test_its_party_s_members_are_as_the_records_hold_them(self):
        """Nothing was kept apart while it was ended: the roster and the
        pools are the party's and the characters' own."""
        services.end_expedition(self.expedition.pk, self.game_master)
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=4)
        services.reopen_expedition(self.expedition.pk, self.game_master)
        rows = services.member_rows(self.expedition, self.game_master)
        kael = next(row for row in rows if row.character.pk == self.kael.pk)
        assert kael.condition is not None
        self.assertEqual(kael.condition.fatigue, self.fatigue - 4)
