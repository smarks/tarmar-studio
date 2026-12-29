"""Undo of a member added or removed, a party chosen and a name changed
(tarmar-studio #592)."""

import json
import time
from collections.abc import Callable
from typing import Any
from unittest import mock

from django.utils import timezone

from characters import services as character_services
from characters.models import Character
from expeditions import combat, encounters, services, undo, views
from expeditions.models import (
    KIND_FIGHT_CLOSED,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.panels import PANEL_PARTY, PANEL_PARTY_GONE, PANEL_TOP_BAR
from expeditions.seating import DEFENDING, figure_ref
from expeditions.services import PAYLOAD_REOPENED
from expeditions.wording import words
from parties.models import Party, PartyMembership, seat_character

from .helpers import (
    ON_EITHER,
    ON_THE_SHEET,
    LiveBoard,
    begin_next_turn,
    keeping_nothing,
    pair,
    set_stance,
    stopped_by_the_dead,
)
from .test_close_and_undo import A_BLOW
from .test_kept import A_SECRET, KeptTestCase, as_they_stand


class RosterUndoTestCase(KeptTestCase):
    def remove_kael(self) -> ExpeditionEvent:
        return services.remove_member(
            self.expedition.pk, self.game_master, self.kael.pk
        )

    def add_kael(self) -> ExpeditionEvent:
        return services.add_member(self.expedition.pk, self.game_master, self.kael.pk)

    def kael_s_place(self) -> PartyMembership:
        return self.party.memberships.get(character=self.kael)

    def in_the_party(self) -> bool:
        return self.party.memberships.filter(character=self.kael).exists()

    def assert_stops(self, line: ExpeditionEvent, why: str = "") -> None:
        """Undo is stopped at the line, for what it changed has changed since
        when no other reason is given."""
        self.assert_undo_stops(line, why or words().refusals.undo_changed_since)


class AMemberRemovedTest(RosterUndoTestCase):
    def test_they_come_back_with_their_place_their_attacks_and_their_fight(self):
        Character.objects.filter(pk=self.kael.pk).update(dice_log=A_SECRET)
        blow = self.act(A_BLOW)
        hurt = self.damage()
        self.assertGreater(sum(hurt), 0)
        set_stance(self.expedition.pk, self.game_master, self.kael_ref, DEFENDING, True)
        stance = self.expedition.events.last()
        seat = Seat.objects.get(member=self.kael)
        rows = (self.kael_s_place(), seat, *Pairing.objects.all())
        self.assertEqual(len(rows), 3)
        before = as_they_stand(rows)

        line = self.remove_kael()
        self.assertFalse(self.in_the_party())
        self.assertFalse(Pairing.objects.exists())
        self.assertEqual(len(self.fight_lines()), 1)
        self.assertNotIn(A_SECRET, json.dumps(line.payload))

        offered = undo.offer(self.expedition)
        self.assertEqual((offered.event, offered.question), (line, ""))
        self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertEqual(as_they_stand(rows), before)
        line.refresh_from_db()
        self.assertEqual(line.payload[PAYLOAD_REOPENED], [self.kael.pk])
        self.assertEqual(len(self.fight_lines()), 2)
        # They are at the table: the next change does not take them off it.
        combat.clear_departed(self.expedition, self.game_master)
        self.assertTrue(Seat.objects.filter(pk=seat.pk).exists())

        self.assert_undoes(stance)
        self.assert_undoes(blow)
        self.assertEqual(self.damage(), (0, 0))

    def test_after_a_turn_begun_since_they_come_back_with_their_place(self):
        """The turn goes back first, and the table is in theirs again."""
        seat = Seat.objects.get(member=self.kael)
        line = self.remove_kael()
        turn = begin_next_turn(
            self.expedition.pk, self.game_master, self.expedition.turn
        )
        self.assert_undoes(turn)
        self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertTrue(self.in_the_party())
        self.assertEqual(Seat.objects.get(member=self.kael).pk, seat.pk)

    def test_one_added_again_on_the_party_s_page_is_left_as_they_are(self):
        line = self.remove_kael()
        seat_character(self.party, self.kael.pk, by=self.player)
        again = as_they_stand([self.kael_s_place()])
        self.assert_stops(line, words().refusals.undo_back_in_party.format(name="Kael"))
        self.assertEqual(as_they_stand([self.kael_s_place()]), again)
        # Done as it says, Undo goes on.
        self.kael_s_place().delete()
        self.assert_undoes(line)
        self.assertTrue(self.in_the_party())

    def test_with_the_party_disbanded_changed_or_the_record_gone_they_stay_out(self):
        def disband() -> None:
            Party.objects.filter(pk=self.party.pk).update(is_deleted=True)

        def change() -> None:
            other = Party.objects.create(name="The Others", owner=self.player)
            Expedition.objects.filter(pk=self.expedition.pk).update(party=other)

        def leave_the_site() -> None:
            Character.objects.get(pk=self.kael.pk).delete()

        # The first two can be put right, and the page says so.
        ways: tuple[Callable[[], None], ...] = (disband, change, leave_the_site)
        for way in ways:
            with self.subTest(way=way.__name__):
                line = self.remove_kael()
                way()
                self.expedition.refresh_from_db()
                self.assert_stops(
                    line, words().refusals.undo_gone if way is leave_the_site else ""
                )
                self.assertFalse(self.in_the_party())
                # As it was, for the next: Undo is stopped at nothing.
                self.nothing_to_undo()
                if way is not leave_the_site:
                    Party.objects.update(is_deleted=False)
                    Expedition.objects.update(party=self.party)
                    self.expedition.refresh_from_db()
                    seat_character(self.party, self.kael.pk, by=self.player)

    def test_with_the_party_s_record_gone_they_stay_out(self):
        line = self.remove_kael()
        self.party.delete()
        self.expedition.refresh_from_db()
        self.assert_stops(line, words().refusals.undo_gone)

    def test_a_seat_they_took_and_left_since_gives_way_to_the_one_they_had(self):
        """Back on the party's page, seated here, and gone there again: the
        table heard nothing, so that seat still stands."""
        kept = Seat.objects.get(member=self.kael)
        line = self.remove_kael()
        seat_character(self.party, self.kael.pk, by=self.player)
        since = self.seat(member=self.kael)
        self.kael_s_place().delete()
        self.assert_undoes(line)
        self.assertEqual(Seat.objects.get(member=self.kael).pk, kept.pk)
        self.assertNotEqual(since.pk, kept.pk)

    def test_a_fight_fought_again_since_goes_back_before_the_removal(self):
        """Back in the party, fought again and ended: each goes back in its
        turn, and so does the first blow, their history whole again."""
        first = self.act(A_BLOW)
        line = self.remove_kael()
        seat_character(self.party, self.kael.pk, by=self.player)
        again = self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, self.kael_ref))
        ended = combat.end_combat(self.expedition.pk, self.game_master)
        assert ended is not None
        self.assert_undoes(ended)
        self.assert_undoes(again)
        # Gone from the party's page again, as the removal left them.
        self.kael_s_place().delete()
        self.assert_undoes(line)
        self.assert_undoes(first)
        self.assertEqual(self.damage(), (0, 0))

    def test_a_deleted_character_cleared_off_the_roster_is_back_on_it(self):
        character_services.soft_delete(self.kael)
        place = self.kael_s_place()
        before = as_they_stand([place])
        self.assert_undoes(self.remove_kael())
        self.assertEqual(as_they_stand([place]), before)
        self.assertTrue(Character.objects.get(pk=self.kael.pk).is_deleted)

    def test_their_record_is_locked_first(self):
        """No longer in the party and with no fight closed, only the line
        names them; an add on the party's page waits for the same lock."""
        self.remove_kael()
        with mock.patch.object(
            character_services,
            "lock_characters",
            wraps=character_services.lock_characters,
        ) as locked:
            self.undo()
        self.assertIn(self.kael.pk, locked.call_args_list[0].args[0])


class AMemberAddedTest(RosterUndoTestCase):
    def test_their_record_is_locked_with_everybody_s_before_any_is_read(self):
        """Not after the others': the add may close a fight of somebody who
        has left, and two adds would each hold what the other waits for."""
        guard = self.a_person("guard")
        self.remove_kael()
        with mock.patch.object(
            character_services,
            "lock_characters",
            wraps=character_services.lock_characters,
        ) as locked:
            self.add_kael()
        self.assertLessEqual(
            {self.kael.pk, guard.character_id}, set(locked.call_args_list[0].args[0])
        )

    def test_they_leave_the_party_and_the_table_and_their_fight_closes(self):
        self.remove_kael()
        line = self.add_kael()
        blow = self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, self.kael_ref))
        # As the release before could leave it: the blow passed over, and the
        # fight open when the add is taken back.
        ExpeditionEvent.objects.filter(pk=blow.pk).update(undone_at=timezone.now())
        self.assert_undoes(line)
        self.assertFalse(self.in_the_party())
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assertFalse(Pairing.objects.exists())
        self.assertEqual(len(self.fight_lines()), 1)
        closed = self.expedition.events.get(kind=KIND_FIGHT_CLOSED)
        self.assertIn(words().combat_panel.closed_left, closed.message)
        self.assertFalse(Character.objects.get(pk=self.kael.pk).is_deleted)

    def test_added_removed_and_brought_back_they_are_taken_out_in_turn(self):
        """The place put back is the one the line of the add names."""
        self.kael_s_place().delete()
        added = self.add_kael()
        removed = self.remove_kael()
        self.assert_undoes(removed)
        self.assertTrue(self.in_the_party())
        self.assert_undoes(added)
        self.assertFalse(self.in_the_party())

    def test_a_place_given_up_since_lets_undo_go_on(self):
        """On the party's page: they are out already, or in it again by somebody
        else's hand, and the party is left as it is either way."""
        for back in (False, True):
            with self.subTest(back=back):
                self.party.memberships.filter(character=self.kael).delete()
                line = self.add_kael()
                self.kael_s_place().delete()
                if back:
                    seat_character(self.party, self.kael.pk, by=self.player)
                self.assertEqual(
                    self.assert_undoes(line).lines, [words().log.undo_place_given_up]
                )
                self.assertEqual(self.in_the_party(), back)

    def test_a_party_disbanded_can_be_restored(self):
        self.kael_s_place().delete()
        line = self.add_kael()
        Party.objects.filter(pk=self.party.pk).update(is_deleted=True)
        self.expedition.refresh_from_db()
        self.assert_stops(line)
        Party.objects.filter(pk=self.party.pk).update(is_deleted=False)
        self.expedition.refresh_from_db()
        self.assertEqual(undo.next_undo(self.expedition), (line, ""))

    def test_one_dead_who_has_left_no_card_is_revived_on_their_sheet(self):
        line = services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=3
        )
        assert line is not None
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        self.assert_stops(line, stopped_by_the_dead("Kael", ON_EITHER))
        self.kael_s_place().delete()
        self.assert_stops(line, stopped_by_the_dead("Kael", ON_THE_SHEET))

    def test_one_who_has_died_since_is_not_taken_out_until_revived(self):
        self.kael_s_place().delete()
        line = self.add_kael()
        death = services.mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, cause="a fall"
        )
        self.assert_stops(death, stopped_by_the_dead(self.kael.name))
        services.revive_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.assert_undoes(line)
        self.assertFalse(self.in_the_party())


class PartyChosenTestCase(RosterUndoTestCase, LiveBoard):
    def choose_the_others(self, *members: Character) -> tuple[Party, ExpeditionEvent]:
        """This expedition's party gone, and another chosen for it."""
        others = Party.objects.create(name="The Others", owner=self.player)
        for member in members:
            seat_character(others, member.pk, by=self.player)
        self.party.delete()
        self.expedition.refresh_from_db()
        line = services.choose_party(self.expedition.pk, self.game_master, others.pk)
        self.expedition.refresh_from_db()
        return others, line


class APartyChosenTest(PartyChosenTestCase):
    def test_the_expedition_has_none_again_and_its_members_leave_this_table(self):
        others, line = self.choose_the_others(self.kael)
        blow = self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, self.kael_ref))
        ExpeditionEvent.objects.filter(pk=blow.pk).update(undone_at=timezone.now())
        self.assert_undoes(line)
        self.expedition.refresh_from_db()
        self.assertIsNone(self.expedition.party_id)
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assertEqual(len(self.fight_lines()), 1)
        # The party keeps its members, and may be chosen again.
        self.assertTrue(others.memberships.filter(character=self.kael).exists())
        services.choose_party(self.expedition.pk, self.game_master, others.pk)

    def test_a_battle_and_another_expedition_its_members_are_in_are_left_alone(self):
        others, line = self.choose_the_others(self.kael)
        elsewhere = services.create_expedition(self.game_master, "Elsewhere", others)
        (their_wolf,) = self.stand(expedition=elsewhere)
        pair(elsewhere.pk, figure_ref(their_wolf.pk), self.kael_ref)
        # A fight of theirs open there.
        elsewhere.seats.filter(member=self.kael).update(
            started_pools={services.STARTED_FATIGUE: 1, services.STARTED_BODY: 1}
        )
        battle = self.on_a_live_board(self.kael)
        rows = (
            battle,
            *battle.combatants.all(),
            elsewhere,
            Character.objects.get(pk=self.kael.pk),
            others,
            *others.memberships.all(),
            *elsewhere.seats.all(),
            *elsewhere.pairings.all(),
        )
        before = as_they_stand(rows)
        self.assert_undoes(line)
        self.assertEqual(as_they_stand(rows), before)

    def test_with_the_party_deleted_since_it_is_gone(self):
        others, line = self.choose_the_others()
        others.delete()
        self.expedition.refresh_from_db()
        self.assert_stops(line, words().refusals.undo_gone)

    def test_with_another_party_since_it_is_left(self):
        _others, line = self.choose_the_others()
        third = Party.objects.create(name="The Third", owner=self.player)
        Expedition.objects.filter(pk=self.expedition.pk).update(party=third)
        self.assert_stops(line)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.party, third)

    def test_the_answer_draws_the_way_to_another_party(self):
        others, line = self.choose_the_others(self.kael)
        self.login_as(self.game_master)
        page = self.client.get(self.expedition.get_absolute_url()).content.decode()
        self.assertNotIn('id="expedition-no-party"', page)
        self.assertIn('id="expedition-party-line"', page)
        response = self.post_json(self.url("undo"), {"sequence": line.sequence})
        panels = response.json()["panels"]
        self.assertIn('id="expedition-no-party"', panels[PANEL_PARTY_GONE])
        self.assertIn(f'value="{others.pk}"', panels[PANEL_PARTY_GONE])
        self.assertIn("csrfmiddlewaretoken", panels[PANEL_PARTY_GONE])
        self.assertNotIn('id="expedition-party-line"', panels[PANEL_TOP_BAR])
        self.assertNotIn(self.kael.name, panels[PANEL_PARTY])


class NameChangedTestCase(RosterUndoTestCase):
    def rename(self, name: str) -> ExpeditionEvent:
        self.expedition.refresh_from_db()
        saved = services.update_field(
            self.expedition.pk,
            self.game_master,
            services.FIELD_NAME,
            name,
            was=self.expedition.name,
        )
        assert saved.event is not None
        return saved.event

    def rename_wolf(self, name: str) -> ExpeditionEvent:
        line = encounters.rename_figure(
            self.expedition.pk, self.game_master, self.wolf.pk, name
        )
        assert line is not None
        return line

    def wolf_s_name(self) -> str:
        return ExpeditionFigure.objects.get(pk=self.wolf.pk).display_name


class ANameChangedTest(NameChangedTestCase):
    def test_the_expedition_s_names_go_back_one_at_a_time(self):
        first = self.expedition.name
        lines = [self.rename("Over the Pass"), self.rename("Home Again")]
        self.assert_undoes(lines[1])
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.name, "Over the Pass")
        self.assert_undoes(lines[0])
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.name, first)

    def test_the_answer_carries_the_name_for_the_page_s_box(self):
        first = self.expedition.name
        line = self.rename("Over the Pass")
        self.login_as(self.game_master)
        answer = self.post_json(self.url("undo"), {"sequence": line.sequence}).json()
        self.assertEqual(answer["name"], first)

    def test_an_answer_s_name_is_read_once_its_time_is_taken(self):
        """A name read before it would carry a later time than its own, and
        the page would write it over a newer one."""
        self.login_as(self.game_master)
        clock = time.time_ns

        def renamed_as_the_time_is_taken() -> int:
            Expedition.objects.filter(pk=self.expedition.pk).update(name="Since")
            return clock()

        def undone() -> dict[str, Any]:
            line = self.rename("Over the Pass")
            return {"sequence": line.sequence}

        def a_name() -> dict[str, Any]:
            self.expedition.refresh_from_db()
            return {"field": "name", "value": "Home", "was": self.expedition.name}

        def notes() -> dict[str, Any]:
            return {"field": "notes", "value": "wolves", "was": ""}

        for address, body in (
            ("undo", undone),
            ("update_field", a_name),
            ("update_field", notes),
        ):
            with self.subTest(body=body.__name__):
                # Another name than the last case left on the record.
                Expedition.objects.filter(pk=self.expedition.pk).update(name="Before")
                sent = body()
                with mock.patch.object(
                    views.time, "time_ns", side_effect=renamed_as_the_time_is_taken
                ):
                    answer = self.post_json(self.url(address), sent).json()
                self.assertEqual((answer["success"], answer["name"]), (True, "Since"))

    def test_a_name_changed_elsewhere_since_stands(self):
        line = self.rename("Over the Pass")
        Expedition.objects.filter(pk=self.expedition.pk).update(name="By hand")
        self.assert_stops(line)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.name, "By hand")

    def test_a_figure_s_name_goes_back(self):
        before = self.wolf_s_name()
        self.assert_undoes(self.rename_wolf("Old One-Eye"))
        self.assertEqual(self.wolf_s_name(), before)

    def test_a_figure_s_name_changed_elsewhere_since_stands(self):
        line = self.rename_wolf("Old One-Eye")
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(display_name="By hand")
        self.assert_stops(line)
        self.assertEqual(self.wolf_s_name(), "By hand")

    def test_one_that_has_its_old_name_by_hand_is_no_other_figure(self):
        """Changed since, and by nobody else's taking of the name."""
        before = self.wolf_s_name()
        line = self.rename_wolf("Old One-Eye")
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(display_name=before)
        self.assert_stops(line, words().refusals.undo_changed_since)
        self.assertEqual(self.wolf_s_name(), before)

    def test_a_name_another_figure_here_has_taken_is_not_taken_from_it(self):
        before = self.wolf_s_name()
        line = self.rename_wolf("Old One-Eye")
        (newcomer,) = self.stand()
        self.assertEqual(newcomer.display_name, before)
        ExpeditionEvent.objects.filter(sequence__gt=line.sequence).update(
            undone_at=timezone.now()
        )
        self.assert_stops(line, words().refusals.undo_name_taken.format(name=before))
        self.assertEqual(self.wolf_s_name(), "Old One-Eye")

    def test_nor_is_it_by_a_figure_or_an_encounter_that_comes_back(self):
        """Two may not stand here under one name, whichever way they came."""

        def remove() -> ExpeditionEvent:
            return self.remove(self.wolf)

        def clear() -> ExpeditionEvent:
            return self.clear(self.wolf.encounter_id)

        name = self.wolf_s_name()
        for way in (remove, clear):
            with self.subTest(way=way.__name__):
                (mate,) = self.stand()
                line = way()
                encounters.rename_figure(
                    self.expedition.pk, self.game_master, mate.pk, name
                )
                ExpeditionEvent.objects.filter(sequence__gt=line.sequence).update(
                    undone_at=timezone.now()
                )
                self.assert_stops(
                    line, words().refusals.undo_name_taken.format(name=name)
                )
                standing = services.standing_figures(self.expedition)
                self.assertEqual(standing.filter(display_name=name).count(), 1)
                self.wolf = mate

    def test_nor_by_any_figure_of_an_encounter_but_the_first(self):
        """Every figure that would come back is asked of, not the first alone."""
        mates = self.stand(3)
        line = self.clear(mates[0].encounter_id)
        encounters.rename_figure(
            self.expedition.pk, self.game_master, self.wolf.pk, mates[2].display_name
        )
        ExpeditionEvent.objects.filter(sequence__gt=line.sequence).update(
            undone_at=timezone.now()
        )
        self.assert_stops(
            line, words().refusals.undo_name_taken.format(name=mates[2].display_name)
        )


class ALineFromBeforeTest(PartyChosenTestCase, NameChangedTestCase):
    """One of each kind written before Undo took it back holds nothing to put
    back."""

    def test_each_stops_undo(self):
        lines: list[Callable[[], ExpeditionEvent]] = [
            self.remove_kael,
            self.add_kael,
            lambda: self.rename("Over the Pass"),
            lambda: self.rename_wolf("Old One-Eye"),
            lambda: self.choose_the_others()[1],
        ]
        for write in lines:
            line = keeping_nothing(write())
            with self.subTest(kind=line.kind):
                self.assert_stops(line, words().refusals.undo_not_held)
