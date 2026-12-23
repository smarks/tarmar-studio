"""What the dashboard's services do, and for whom (issue #427)."""

from unittest.mock import patch

from django.core.exceptions import PermissionDenied

from characters import services as character_services
from characters.models import Character
from characters.services import CharacterChangeError
from common.test_helpers import FacesRoller, create_character
from expeditions import services
from expeditions.models import (
    KIND_DEATH,
    KIND_ENDED,
    KIND_MEMBER_ADDED,
    KIND_MEMBER_REMOVED,
    KIND_PARTY_CHOSEN,
    KIND_POOLS,
    KIND_REVIVE,
    KIND_STARTED,
    KIND_SURVIVAL_SAVE,
    Expedition,
)
from expeditions.services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    PAYLOAD_CHARACTER,
    ExpeditionRefusal,
    NotAMember,
)
from expeditions.wording import words
from parties.models import Party, PartyMembership

from .helpers import ExpeditionTestCase, with_fixed_wording


class OnlyAGameMasterTest(ExpeditionTestCase):
    """Every service that changes anything refuses a player, whatever view
    did or did not gate the request before it."""

    def test_every_changing_service_refuses_a_player(self):
        stranger = create_character(self.player, name="Stranger")
        calls = {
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
            "roll_member_survival_save": lambda: services.roll_member_survival_save(
                self.expedition.pk, self.player, self.kael.pk
            ),
            "mark_member_dead": lambda: services.mark_member_dead(
                self.expedition.pk, self.player, self.kael.pk, "a fall"
            ),
        }
        for name, call in calls.items():
            with self.subTest(service=name), self.assertRaises(PermissionDenied):
                call()
        self.assertEqual(self.kinds(), [KIND_STARTED])
        self.assertEqual(Expedition.objects.count(), 1)
        self.assertEqual(self.party.memberships.count(), 2)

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
        self.assertEqual(event.payload, {PAYLOAD_CHARACTER: tarn.pk})
        self.assertFalse(event.undoable)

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
        self.assertFalse(row.save_due)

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
                self.assertEqual(row.save_due, state == "dying")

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
            "roll_member_survival_save": lambda: services.roll_member_survival_save(
                expedition.pk, self.game_master, character.pk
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
        real = character_services.roll_survival_save

        def rolled(character_id, **kwargs):
            return real(character_id, roller=FacesRoller(*faces), **kwargs)

        with patch.object(character_services, "roll_survival_save", rolled):
            event = services.roll_member_survival_save(
                self.expedition.pk, self.game_master, self.kael.pk
            )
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
        self.assertFalse(event.undoable)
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

    def test_no_save_is_rolled_for_someone_who_is_not_dying(self):
        with self.assertRaises(CharacterChangeError):
            services.roll_member_survival_save(
                self.expedition.pk, self.game_master, self.kael.pk
            )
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
