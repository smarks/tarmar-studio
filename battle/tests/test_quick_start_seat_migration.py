"""The data migration that seats quick-start players in their characters (#237)."""

from importlib import import_module

from django.apps import apps as installed_apps

from battle.models import Battle, BattleCombatant
from battle.persistence import TARMAR_PROFILE
from battle.services import create_battle, quick_start
from common.test_helpers import BaseTestCase, create_character

MIGRATION = import_module("battle.migrations.0021_quick_start_seats_its_player")


class QuickStartSeatMigrationTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="oldquick237")
        self.character = create_character(self.player, name="Wren Ashby")

    def quick_started_before_the_fix(self) -> BattleCombatant:
        """A quick-start battle as #202 left it: the player's figure unseated."""
        battle = quick_start(
            self.player, character_id=self.character.pk, rules_profile=TARMAR_PROFILE
        )
        figure = battle.combatants.get(character=self.character)
        figure.player = None
        figure.save(update_fields=["player"])
        return figure

    def migrate(self) -> None:
        MIGRATION.seat_quick_start_players(installed_apps, None)

    def unmigrate(self) -> None:
        MIGRATION.unseat_quick_start_players(installed_apps, None)

    def test_an_unfinished_quick_start_seats_its_player(self):
        figure = self.quick_started_before_the_fix()

        self.migrate()

        figure.refresh_from_db()
        self.assertEqual(figure.player, self.player)

    def test_what_is_not_recognised_as_a_quick_start_is_left(self):
        renamed = self.quick_started_before_the_fix()
        Battle.objects.filter(pk=renamed.battle_id).update(name="Wren's grudge")
        finished = self.quick_started_before_the_fix()
        Battle.objects.filter(pk=finished.battle_id).update(
            status=Battle.STATUS_FINISHED
        )
        # A full setup of the player's character and a generated fighter.
        setup = create_battle(
            self.player, name="Setup", count=1, character_ids=(self.character.pk,)
        ).combatants.get(character=self.character)

        self.migrate()

        for figure in (renamed, finished, setup):
            with self.subTest(battle=figure.battle.name):
                figure.refresh_from_db()
                self.assertIsNone(figure.player)

    def test_the_reverse_leaves_the_figure_unseated_again(self):
        """As the code before #237 left it; a full setup's seat is not touched."""
        figure = self.quick_started_before_the_fix()
        other_character = create_character(self.player, name="Bram Ashby")
        seated_elsewhere = create_battle(
            self.player,
            name="Seated",
            count=1,
            character_ids=(other_character.pk,),
            seated_character_ids=(other_character.pk,),
        ).combatants.get(character=other_character)

        self.migrate()
        self.unmigrate()

        figure.refresh_from_db()
        seated_elsewhere.refresh_from_db()
        self.assertIsNone(figure.player)
        self.assertEqual(seated_elsewhere.player, self.player)
