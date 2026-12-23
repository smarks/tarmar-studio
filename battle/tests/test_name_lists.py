"""Every battle sentence that names several figures lists them as a sentence
does, "Ada, Bram and Cy", with the configured ``common.and_word``
(tarmar-studio #390), as the engine's own log lines do since v0.9.35.

Each expected line is built here from the configured sentence and
``common.and_word``, not through :func:`battle.wording.listed`, so a call site
that joins with commas alone fails rather than agreeing with itself.
"""

from unittest import mock

from django.test import SimpleTestCase
from django.utils.html import escape

from battle import profiles, services, viewmodel
from battle.classic_adaptation import ClassicRoster
from battle.models import Battle, BattleEvent
from battle.persistence import CLASSIC_PROFILE
from battle.refusal_words import refusal_words
from battle.services import (
    advance_turn,
    bare_handed_line,
    create_battle,
    stale_pools_refusal,
    unarmed_line,
)
from battle.views import with_bold_names
from battle.wording import listed, named_in, words
from common.test_helpers import BaseTestCase


def and_word() -> str:
    """The configured word before the last name."""
    return words().common.and_word


class ListedTest(SimpleTestCase):
    def test_names_are_listed_with_the_configured_word_before_the_last(self):
        self.assertEqual(listed([]), "")
        self.assertEqual(listed(["Ada"]), "Ada")
        self.assertEqual(listed(["Ada", "Bram"]), f"Ada {and_word()} Bram")
        self.assertEqual(listed(["Ada", "Bram", "Cy"]), f"Ada, Bram {and_word()} Cy")

    def test_one_name_takes_the_one_sentence_and_more_the_other(self):
        self.assertEqual(
            named_in(["Ada"], "{names} stays", "{names} stay"), "Ada stays"
        )
        self.assertEqual(
            named_in(["Ada", "Bram"], "{names} stays", "{names} stay"),
            f"Ada {and_word()} Bram stay",
        )


class ServiceSentencesTest(SimpleTestCase):
    """The sentences built from a list of names alone."""

    def test_the_stale_pools_refusal(self):
        self.assertEqual(
            stale_pools_refusal(["Ada", "Bram", "Cy"]),
            refusal_words().services.stale_pools.format(
                names=f"Ada, Bram {and_word()} Cy"
            ),
        )

    def test_the_unarmed_line(self):
        said = words().services
        self.assertEqual(
            unarmed_line(["Ada", "Bram"]),
            said.unarmed.format(names=f"Ada {and_word()} Bram"),
        )
        self.assertEqual(unarmed_line(["Ada"]), said.unarmed_one.format(names="Ada"))

    def test_the_bare_handed_line(self):
        battle = mock.Mock(is_over=False)
        with mock.patch.object(
            services, "bare_handed_figures", return_value=["Ada", "Bram"]
        ):
            line = bare_handed_line(battle)
        self.assertEqual(
            line, words().services.bare_handed.format(names=f"Ada {and_word()} Bram")
        )

    def test_the_figures_a_player_decides_for(self):
        """The bold names of the lobby and the control panel (#334)."""
        sentence = words().control.my_figures_lede
        self.assertEqual(
            with_bold_names(sentence, ["Ada", "B&o"]),
            escape(sentence).format(
                names=f"<strong>Ada</strong> {escape(and_word())} "
                "<strong>B&amp;o</strong>"
            ),
        )


class CrossingNotesTest(BaseTestCase):
    """What a Tarmar roster lost crossing into a classic battle."""

    def test_each_note_lists_its_names(self):
        battle = create_battle(self.create_dm(), name="Crossing", count=2, seed=3)
        roster = ClassicRoster(
            figures=[],
            disarmed=("Ada", "Bram"),
            wizards=("Cy", "Dorn"),
            unspelled=("Ebba", "Finn", "Gale"),
        )
        said = words().services
        notes = services._record_crossing(battle, roster)
        self.assertEqual(
            [note.message for note in notes],
            [
                said.re_armed.format(names=f"Ada {and_word()} Bram"),
                said.no_spell_crosses.format(names=f"Cy {and_word()} Dorn"),
                said.reach_no_spell.format(names=f"Ebba, Finn {and_word()} Gale"),
            ],
        )


class VictoryLineTest(BaseTestCase):
    def test_the_team_victory_names_the_teammates_with_and(self):
        battle = create_battle(
            self.create_dm(),
            name="Walkover",
            count=2,
            seed=11,
            fighter_teams=("Red", "Red"),
        )
        battle, events = advance_turn(battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_FINISHED)
        victory = events[-1]
        rows = battle.combatants.in_bulk(victory.payload["winners"])
        first, second = (rows[pk].display_name for pk in victory.payload["winners"])
        self.assertEqual(
            victory.message,
            words().services.team_victorious.format(
                team="Red", names=f"{first} {and_word()} {second}"
            ),
        )


class StaysDeadTest(BaseTestCase):
    """A restart names every figure the record keeps dead in one line."""

    def test_two_dead_are_named_with_and(self):
        game_master = self.create_dm()
        battle = create_battle(
            game_master, name="Two down", count=3, seed=5, writes_to_records=False
        )
        state = battle.state_json
        dead = state["combatants"][:2]
        for combatant in dead:
            combatant["alive"] = False
            combatant["conscious"] = False
        Battle.objects.filter(pk=battle.pk).update(state_json=state)
        with mock.patch.object(
            services,
            "_lay_recorded_dead",
            return_value=[combatant["name"] for combatant in dead],
        ):
            services.restart_battle(battle.pk, is_game_master=True)
        (line,) = BattleEvent.objects.filter(
            battle=battle, payload__has_key="laid_dead"
        )
        first, second = (combatant["name"] for combatant in dead)
        self.assertEqual(
            line.message,
            words().services.stay_dead.format(names=f"{first} {and_word()} {second}"),
        )


class PostureWordTest(SimpleTestCase):
    """A conscious figure is named by its posture, not called standing when
    it lies (tarmar-studio #390)."""

    def test_each_posture_has_its_own_word(self):
        said = words().figure_state
        for posture, word in (
            (viewmodel.STANDING, said.standing),
            (viewmodel.KNEELING, said.kneeling),
            (viewmodel.PRONE, said.prone),
        ):
            with self.subTest(posture=posture):
                self.assertEqual(viewmodel.state_word(True, True, posture), word)
        self.assertEqual(
            viewmodel.state_word(True, False, viewmodel.PRONE), said.unconscious
        )
        self.assertEqual(viewmodel.state_word(False, False, viewmodel.PRONE), said.dead)

    def test_a_posture_with_no_word_is_refused(self):
        with self.assertRaises(KeyError):
            viewmodel.state_word(True, True, "sitting")


class ViewCarriesPostureTest(BaseTestCase):
    """The board's view says how each figure lies, so a sentence about a
    conscious figure can follow it (tarmar-studio #390)."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()

    def posture_of_first(self, battle: Battle) -> str:
        return profiles.view_of(battle)["combatants"][0][viewmodel.POSTURE_KEY]

    def test_a_prone_tarmar_figure_is_prone_in_the_view(self):
        battle = create_battle(self.game_master, name="Down", count=2, seed=3)
        self.assertEqual(self.posture_of_first(battle), viewmodel.STANDING)
        state = battle.state_json
        state["combatants"][0]["prone"] = True
        Battle.objects.filter(pk=battle.pk).update(state_json=state)
        battle.refresh_from_db()
        self.assertEqual(self.posture_of_first(battle), viewmodel.PRONE)

    def test_a_classic_figure_keeps_its_posture_in_the_view(self):
        battle = create_battle(
            self.game_master,
            name="Kneel",
            count=2,
            seed=3,
            rules_profile=CLASSIC_PROFILE,
        )
        for posture in (viewmodel.KNEELING, viewmodel.PRONE):
            with self.subTest(posture=posture):
                state = battle.state_json
                state["figures"][0]["posture"] = posture
                Battle.objects.filter(pk=battle.pk).update(state_json=state)
                battle.refresh_from_db()
                self.assertEqual(self.posture_of_first(battle), posture)
