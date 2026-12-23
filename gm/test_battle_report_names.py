"""The session's fight notices list names with "and" and name a conscious
figure by its posture (tarmar-studio #390)."""

from django.test import SimpleTestCase

from battle import viewmodel
from battle.models import Battle
from battle.wording import words
from common.test_helpers import BaseTestCase, create_character

from .battle_report import combatant_line, fight_verdict
from .fight import PARTY_TEAM, start_fight
from .models import GMSession
from .refusal_words import refusal_words


class WinnersListedTest(BaseTestCase):
    def test_the_party_that_won_is_named_with_and(self):
        game_master = self.create_dm(username="names-gm")
        session = GMSession.objects.create(name="N", user=game_master)
        for name in ("Mira", "Bram"):
            session.characters.add(create_character(game_master, name=name))
        battle = start_fight(session, foes_text="gray wolf", seed=3).battle
        battle.status = Battle.STATUS_FINISHED
        battle.save(update_fields=["status"])
        mira = battle.combatants.get(display_name="Mira")
        bram = battle.combatants.get(display_name="Bram")
        battle.events.create(
            turn=1,
            phase=6,
            sequence=900,
            event_type="info",
            actor=PARTY_TEAM,
            payload={"winner_team": PARTY_TEAM, "winners": [mira.pk, bram.pk]},
            message="the line the battle wrote",
        )
        text = fight_verdict(battle)
        assert text is not None
        self.assertIn(
            refusal_words().battle_report.party_victorious.format(
                names=f"Mira {words().common.and_word} Bram"
            ),
            text,
        )


class PostureInTheSummaryTest(SimpleTestCase):
    """A figure lying down but awake is not called standing."""

    def line(self, posture: str) -> str:
        return combatant_line(
            {
                "name": "Mira",
                "alive": True,
                "conscious": True,
                viewmodel.POSTURE_KEY: posture,
                "pools": [],
            }
        )

    def test_each_posture_is_named(self):
        said = words().figure_state
        for posture, word in (
            (viewmodel.STANDING, said.standing),
            (viewmodel.KNEELING, said.kneeling),
            (viewmodel.PRONE, said.prone),
        ):
            with self.subTest(posture=posture):
                self.assertEqual(self.line(posture), f"Mira: {word}; ")
