"""End combat is off, saying why beside it, when there is nothing to end
(issue #544): exactly when ``expeditions.combat.end_combat`` would answer
that it ended nothing. The page and the service share one test of it
(``expeditions.combat.fight_to_end``), and every answer that can change it
draws the button again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.core import serializers
from django.db import transaction
from django.utils import timezone

from characters.models import Character
from expeditions import combat, free_options, workbench
from expeditions.combat import figure_ref, member_ref
from expeditions.models import (
    Encounter,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.panels import PANEL_COMBAT
from expeditions.seating import DODGING, NOBODY
from parties.models import PartyMembership

from .helpers import (
    ControlsReading,
    action_form,
    pair,
    set_stance,
    with_fixed_wording,
)
from .test_refine import form_fields

END_COMBAT = "expedition-end-combat"


class EndCombatControlTestCase(ControlsReading):
    def setUp(self):
        super().setUp()
        (self.wolf,) = self.stand()
        self.kael_ref = member_ref(self.kael.pk)
        self.wolf_ref = figure_ref(self.wolf.pk)

    def assert_nothing_to_end(self, panel: str) -> None:
        self.assert_left_out(panel, END_COMBAT)

    def take_a_stance(self, ref: str) -> Any:
        return set_stance(self.expedition.pk, self.game_master, ref, DODGING, True)


@with_fixed_wording
class EndCombatIsLeftOutExactlyWhenItEndsNothingTest(EndCombatControlTestCase):
    """The button as the page draws it, against what the press would do."""

    def ends_something(self) -> bool:
        """Whether End combat, pressed now, would end a fight: pressed, and
        everything it did taken back."""
        with transaction.atomic():
            event = combat.end_combat(self.expedition.pk, self.game_master)
            transaction.set_rollback(True)
        return event is not None

    def assert_the_page_agrees(self, *, something: bool) -> None:
        self.assertIs(self.ends_something(), something)
        page = self.drawn_page()
        if something:
            self.assert_there(page, END_COMBAT)
        else:
            self.assert_nothing_to_end(page)

    def member_leaves_elsewhere(self) -> None:
        """Kael leaves the party on another page: the dashboard hears
        nothing, and the seat stays until the next change to the table."""
        PartyMembership.objects.filter(party=self.party, character=self.kael).delete()

    def encounter_goes(self) -> None:
        """The wolf's encounter is cleared, its seat still in the records."""
        Encounter.objects.filter(pk=self.wolf.encounter_id).update(
            cleared_at=timezone.now()
        )

    def test_figures_standing_and_nobody_seated_is_nothing_to_end(self):
        self.assertFalse(Seat.objects.exists())
        self.assert_the_page_agrees(something=False)

    def test_somebody_seated_with_no_turn_counted_is_a_fight_to_end(self):
        pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        self.assert_the_page_agrees(something=True)

    def test_a_turn_counted_or_initiative_rolled_is_a_fight_with_nobody_seated(self):
        self.roll_initiative_as_shown()
        self.assertFalse(Seat.objects.exists())
        self.assert_the_page_agrees(something=True)
        Expedition.objects.filter(pk=self.expedition.pk).update(turn=2, initiative={})
        self.assert_the_page_agrees(something=True)

    def test_a_seat_left_by_someone_who_has_departed_is_nothing_to_end(self):
        """The seat of somebody who has left the table is nothing to end,
        by the page's count and by End combat's."""
        for ref, departs in (
            (self.kael_ref, self.member_leaves_elsewhere),
            (self.wolf_ref, self.encounter_goes),
        ):
            with self.subTest(ref=ref):
                Seat.objects.all().delete()
                self.take_a_stance(ref)
                self.assert_the_page_agrees(something=True)
                departs()
                self.assertTrue(Seat.objects.exists())
                self.assert_the_page_agrees(something=False)

    def test_one_departed_and_another_seated_is_a_fight_to_end(self):
        pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        self.member_leaves_elsewhere()
        self.assert_the_page_agrees(something=True)

    def everything_kept(self) -> dict[str, str]:
        """Every record End combat may write to, whole, by its model."""
        return {
            model.__name__: serializers.serialize("json", model.objects.order_by("pk"))
            for model in (
                Expedition,
                ExpeditionEvent,
                ExpeditionFigure,
                Seat,
                Pairing,
                Workbench,
                Character,
            )
        }

    def test_with_nothing_to_end_a_press_changes_nothing(self):
        """A press from a page drawn while there was a fight: the choices
        made on the workbench since stay, and so does all else."""

        def nobody_seated() -> None:
            self.assertFalse(Seat.objects.exists())

        def one_departed_is() -> None:
            self.take_a_stance(self.wolf_ref)
            self.encounter_goes()
            self.assertTrue(Seat.objects.exists())

        for arrange in (nobody_seated, one_departed_is):
            with self.subTest(arrange=arrange.__name__):
                arrange()
                Workbench.objects.update_or_create(
                    expedition=self.expedition,
                    game_master=self.game_master,
                    defaults={"actor": self.kael_ref},
                )
                before = self.everything_kept()
                self.assertIsNone(
                    combat.end_combat(self.expedition.pk, self.game_master)
                )
                self.assertEqual(self.everything_kept(), before)

    def test_the_test_of_it_makes_no_query_of_its_own(self):
        self.take_a_stance(self.kael_ref)
        expedition = Expedition.objects.get(pk=self.expedition.pk)
        seats = combat.seats_at_the_table(expedition)
        with self.assertNumQueries(0):
            self.assertTrue(combat.fight_to_end(expedition, seats))
            # Seats never saved, made to draw those who have none, are none.
            unsaved = [seat for seat in seats if seat.pk is None]
            self.assertTrue(unsaved)
            self.assertFalse(combat.fight_to_end(expedition, unsaved))


@with_fixed_wording
class EndCombatDrawnAgainTest(EndCombatControlTestCase):
    """Every answer that can change what there is to end draws the button as
    it then stands."""

    def panel_after(self, name: str, *args: int, **body: Any) -> str:
        """The combat panel the answer to a press carries."""
        response = self.post_json(self.url(name, *args), body)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["panels"][PANEL_COMBAT]

    def undo_panel(self) -> str:
        return self.panel_after("undo", sequence=self.shown_undo())

    def stance_panel(self, ref: str) -> str:
        """The panel after a fighter who had no seat goes down, chosen and
        accepted on the workbench."""
        for control, value in (
            (workbench.ACTOR, ref),
            (workbench.TARGET, NOBODY),
            (workbench.LETTER, free_options.GOES_DOWN),
        ):
            panel = self.panel_after(
                "workbench_choose", seen=self.seen(), **{control: value}
            )
        return self.panel_after("action_accept", **form_fields(action_form(panel)))

    def seen(self) -> str:
        return workbench.reading(
            Expedition.objects.get(pk=self.expedition.pk), self.game_master
        ).mark

    def initiative_panel(self) -> str:
        return self.panel_after("roll_initiative", **self.initiative_sent())

    def test_a_stance_brings_it_and_end_combat_takes_it_away(self):
        self.assert_there(self.stance_panel(self.kael_ref), END_COMBAT)
        self.assert_nothing_to_end(self.panel_after("end_combat", **self.in_its_turn()))
        self.assert_nothing_to_end(self.drawn_page())

    def test_initiative_brings_it_and_its_undo_takes_it_away(self):
        self.assert_there(self.initiative_panel(), END_COMBAT)
        self.assert_nothing_to_end(self.undo_panel())

    def test_next_turn_brings_it(self):
        without = workbench.turn_standing(self.expedition).mark
        self.assert_there(
            self.panel_after("end_turn", turn="0", without=without), END_COMBAT
        )

    def test_the_only_one_seated_leaving_takes_it_away(self):
        """A member removed, a figure removed, an encounter cleared, and an
        encounter's arrival undone: each takes the seat with it."""

        def the_wolf_anew() -> ExpeditionFigure:
            (wolf,) = self.stand()
            return wolf

        def removed(wolf: ExpeditionFigure) -> str:
            return self.panel_after("figure_remove", wolf.pk)

        def cleared(wolf: ExpeditionFigure) -> str:
            return self.panel_after("encounter_clear", wolf.encounter_id)

        def arrival_undone(_wolf: ExpeditionFigure) -> str:
            return self.undo_panel()

        self.assert_there(self.stance_panel(self.kael_ref), END_COMBAT)
        self.assert_nothing_to_end(self.panel_after("party_remove", self.kael.pk))
        leaves: tuple[Callable[[ExpeditionFigure], str], ...] = (
            removed,
            cleared,
            arrival_undone,
        )
        for leaving in leaves:
            with self.subTest(leaving=leaving.__name__):
                wolf = the_wolf_anew()
                self.assert_there(self.stance_panel(figure_ref(wolf.pk)), END_COMBAT)
                self.assert_nothing_to_end(leaving(wolf))

    def test_somebody_added_leaves_it_as_it_was(self):
        self.party.memberships.filter(character=self.mira).delete()
        added = self.panel_after("party_add", character_id=self.mira.pk)
        self.assert_nothing_to_end(added)
        self.stance_panel(self.kael_ref)
        beast = self.wolf.beast
        assert beast is not None
        added = self.panel_after("beasts_add", beast=beast.slug, count="1")
        self.assert_there(added, END_COMBAT)

    def test_a_page_drawn_before_the_fight_ended_is_drawn_again_without_it(self):
        """Pressed from another tab that still shows it on: nothing is ended
        twice, and the answer draws it off."""
        self.stance_panel(self.kael_ref)
        self.panel_after(
            "end_turn",
            turn="0",
            without=workbench.turn_standing(self.expedition).mark,
        )
        drawn_in = self.in_its_turn()
        self.panel_after("end_combat", **drawn_in)
        self.assertNotEqual(self.in_its_turn(), drawn_in)
        lines = self.kinds()
        self.assert_nothing_to_end(self.panel_after("end_combat", **drawn_in))
        self.assertEqual(self.kinds(), lines)
