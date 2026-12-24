"""How a finished battle came out, in sentences (tarmar-studio #366).

The result is built from the board's state and the log's stored payloads.
These tests fight real battles to their end and hold each cause to the rolls
behind it, then compose the endings a fight reaches only by chance: a Runaway
of the figure's own or caught from another, a debt, a failed save, a draw, a
log that cannot say. Run under fixed words (``rulings_words``), so each proves
which sentence was printed and what filled it, not the shipped file's wording.
"""

import json
import re
from unittest import mock

from django.urls import reverse

from battle import profiles, viewmodel
from battle.battle_result import BattleResult, result_of
from battle.log_lines import spell_name
from battle.models import Battle, BattleCombatant, BattleEvent
from battle.persistence import CLASSIC_PROFILE
from battle.services import (
    RESNAPSHOT_KEY,
    advance_turn,
    create_battle,
    rename_combatant,
    restart_battle,
)
from battle.views import BATTLE_RESULT_HTML_KEY
from battle.wording import listed
from common.test_helpers import BaseTestCase

from .rulings_words import FIXED_WORDS, with_fixed_words

SAID = FIXED_WORDS.battle_result
STATES = FIXED_WORDS.figure_state
SPELL = "fire_missile"
BALL = "fire_ball"
#: A fight of two teams of two in which both losers' falls are blamed on a blow.
TEAM_FIGHT_SEED = 3
#: The same two teams of two, a fight that ends with both winners conscious.
TWO_LEFT_SEED = 1


def fought(owner, **options) -> Battle:
    """A battle the AI has fought to its end."""
    battle = create_battle(owner, name="Pit", **options)
    while not battle.is_over:
        battle, _events = advance_turn(battle.pk)
    return battle


def result_for(battle: Battle) -> BattleResult:
    """The result of a battle that is over."""
    result = result_of(battle)
    assert result is not None
    return result


@with_fixed_words
class FoughtBattleResultTest(BaseTestCase):
    """Real fights: who the board leaves standing, and what their log holds."""

    def test_each_fall_by_damage_names_the_roll_that_did_it(self) -> None:
        owner = self.create_dm()
        blows = 0
        for seed in (2, 4, 6, 8):
            battle = fought(owner, count=2, seed=seed)
            by_name = {
                entry["name"]: entry for entry in battle.state_json["combatants"]
            }
            (loser,) = [
                entry
                for entry in by_name.values()
                if not (entry["alive"] and entry["conscious"])
            ]
            (winner,) = [entry for entry in by_name.values() if entry != loser]
            result = result_for(battle)
            with self.subTest(seed=seed):
                self.assertEqual(
                    result.headline, SAID.winner.format(name=winner["name"])
                )
                fall = battle.events.filter(
                    message=f"{loser['name']} collapses unconscious"
                ).latest("sequence")
                strike = battle.events.get(sequence=fall.payload["chain"][0])
                if strike.payload["purpose"] != "attack" or not loser["alive"]:
                    continue
                blows += 1
                blow = battle.events.get(payload__attack_roll=strike.sequence)
                self.assertEqual(strike.actor, winner["name"])
                self.assertEqual(
                    result.fallen,
                    (
                        SAID.fallen_because.format(
                            name=loser["name"],
                            state=STATES.unconscious,
                            cause=SAID.blow.format(
                                name=winner["name"], weapon=blow.payload["weapon"]
                            ),
                        ),
                    ),
                )
        self.assertGreater(blows, 0)

    def test_a_classic_battle_says_the_state_alone(self) -> None:
        battle = fought(
            self.create_dm(), count=2, seed=2, rules_profile=CLASSIC_PROFILE
        )
        result = result_for(battle)
        self.assertTrue(result.headline)
        (line,) = result.fallen
        self.assertIn(
            line,
            {
                SAID.fallen.format(name=combatant.display_name, state=state)
                for combatant in battle.combatants.all()
                for state in (STATES.unconscious, STATES.dead)
            },
        )

    def test_the_last_team_wins(self) -> None:
        battle = fought(
            self.create_dm(),
            count=4,
            seed=3,
            fighter_teams=("Red", "Red", "Blue", "Blue"),
        )
        standing = [
            entry
            for entry in battle.state_json["combatants"]
            if entry["alive"] and entry["conscious"]
        ]
        self.assertEqual(len({entry["team"] for entry in standing}), 1)
        result = result_for(battle)
        self.assertEqual(
            result.headline,
            SAID.winning_team.format(
                team=standing[0]["team"],
                names=listed([entry["name"] for entry in standing]),
            ),
        )
        self.assertEqual(len(result.fallen), 4 - len(standing))


@with_fixed_words
class LyingWinnerTest(BaseTestCase):
    """A winner still conscious wins whether it stands, kneels or lies
    (tarmar-studio #390): the headline names every conscious figure, not
    only the standing ones."""

    def winners(self, battle: Battle) -> list[str]:
        """The names of the figures still conscious, in board order."""
        return [
            figure["name"]
            for figure in profiles.view_of(battle)["combatants"]
            if figure["conscious"]
        ]

    def lay(self, battle: Battle, name: str, posture: str) -> Battle:
        """``battle`` with the figure named ``name`` put in ``posture``."""
        state = battle.state_json
        if battle.rules_profile == CLASSIC_PROFILE:
            (figure,) = [entry for entry in state["figures"] if entry["name"] == name]
            figure["posture"] = posture
        else:
            (figure,) = [
                entry for entry in state["combatants"] if entry["name"] == name
            ]
            figure["prone"] = posture == viewmodel.PRONE
        Battle.objects.filter(pk=battle.pk).update(state_json=state)
        return Battle.objects.get(pk=battle.pk)

    def assert_headline_kept(self, battle: Battle, postures: tuple[str, ...]) -> None:
        """The headline is the same with the first winner in each posture."""
        winners = self.winners(battle)
        before = result_for(battle).headline
        self.assertIn(listed(winners), before)
        for posture in postures:
            with self.subTest(posture=posture):
                laid = self.lay(battle, winners[0], posture)
                (figure,) = [
                    figure
                    for figure in profiles.view_of(laid)["combatants"]
                    if figure["name"] == winners[0]
                ]
                self.assertEqual(figure[viewmodel.POSTURE_KEY], posture)
                self.assertEqual(result_for(laid).headline, before)

    def test_a_prone_winner_still_wins(self) -> None:
        battle = fought(self.create_dm(), count=2, seed=2)
        (winner,) = self.winners(battle)
        self.assertEqual(result_for(battle).headline, SAID.winner.format(name=winner))
        self.assert_headline_kept(battle, (viewmodel.PRONE,))

    def test_a_kneeling_or_prone_classic_winner_still_wins(self) -> None:
        battle = fought(
            self.create_dm(), count=2, seed=2, rules_profile=CLASSIC_PROFILE
        )
        self.assert_headline_kept(battle, (viewmodel.KNEELING, viewmodel.PRONE))

    def test_a_lying_teammate_is_still_conscious(self) -> None:
        battle = fought(
            self.create_dm(),
            count=4,
            seed=TWO_LEFT_SEED,
            fighter_teams=("Red", "Red", "Blue", "Blue"),
        )
        winners = self.winners(battle)
        self.assertEqual(len(winners), 2)
        team = battle.combatants.get(display_name=winners[0]).team
        self.assertEqual(
            result_for(battle).headline,
            SAID.winning_team.format(team=team, names=listed(winners)),
        )
        self.assert_headline_kept(battle, (viewmodel.PRONE,))


@with_fixed_words
class RenamedSinceTest(BaseTestCase):
    """Names change hands after a real fight, and each cause stays with the
    figure whose it was: the result reads as it did, in the names of today."""

    def setUp(self) -> None:
        self.battle = fought(
            self.create_dm(),
            count=4,
            seed=TEAM_FIGHT_SEED,
            fighter_teams=("Red", "Red", "Blue", "Blue"),
        )
        self.names = dict(self.battle.combatants.values_list("pk", "display_name"))
        standing = {
            entry["combatant_id"]
            for entry in self.battle.state_json["combatants"]
            if entry["alive"] and entry["conscious"]
        }
        self.losers = sorted(self.names.keys() - standing)
        self.winners = sorted(standing)

    def sentences(self) -> list[str]:
        """Every sentence of the result."""
        result = result_for(self.battle)
        return [result.headline, *result.fallen]

    def assert_renamed_only(self, *renames: tuple[int, str]) -> None:
        """The result after ``renames`` is the one before them, with each
        name changed for the one its figure has now."""
        before = self.sentences()
        for figure, name in renames:
            rename_combatant(self.battle.pk, figure, name)
        self.battle.refresh_from_db()
        now = dict(self.battle.combatants.values_list("pk", "display_name"))
        renamed = {self.names[pk]: now[pk] for pk in self.names}
        either = re.compile("|".join(map(re.escape, renamed)))
        self.assertEqual(
            self.sentences(),
            [either.sub(lambda name: renamed[name[0]], line) for line in before],
        )

    def swapped(self, first: int, second: int) -> tuple[tuple[int, str], ...]:
        """The renames by which two figures exchange names."""
        return (
            (first, "Nobody Yet"),
            (second, self.names[first]),
            (first, self.names[second]),
        )

    def killer_and_teammate(self) -> tuple[int, int]:
        """A figure some loser's sentence blames, and another of its side."""
        teams = dict(self.battle.combatants.values_list("pk", "team"))
        fallen = dict(zip(self.losers, result_for(self.battle).fallen, strict=True))
        for loser, line in fallen.items():
            for figure, name in self.names.items():
                if figure != loser and name in line:
                    (teammate,) = [
                        other
                        for other in teams
                        if other != figure and teams[other] == teams[figure]
                    ]
                    return figure, teammate
        raise AssertionError("nobody is blamed for a fall")

    def test_every_loser_of_the_fight_has_a_cause(self) -> None:
        """What the tests below would lose were a name not followed."""
        self.assertGreater(len(self.losers), 1)
        said = result_for(self.battle).fallen
        self.assertEqual(len(set(said)), len(said))
        for loser, line in zip(self.losers, said, strict=True):
            for state in (STATES.unconscious, STATES.dead):
                self.assertNotEqual(
                    line, SAID.fallen.format(name=self.names[loser], state=state)
                )

    def test_the_killer_renamed_and_a_teammate_given_the_old_name(self) -> None:
        killer, teammate = self.killer_and_teammate()
        self.assert_renamed_only(
            (killer, "Someone Else"), (teammate, self.names[killer])
        )

    def test_two_losers_who_swap_names(self) -> None:
        self.assert_renamed_only(*self.swapped(*self.losers[:2]))

    def test_the_winner_and_a_loser_who_swap_names(self) -> None:
        for loser in self.losers:
            with self.subTest(loser=loser):
                self.assert_renamed_only(*self.swapped(self.winners[0], loser))
                self.names = dict(
                    self.battle.combatants.values_list("pk", "display_name")
                )

    def test_one_fallen_figure_renamed(self) -> None:
        self.assert_renamed_only((self.losers[0], "Someone Else"))


@with_fixed_words
class ComposedResultTest(BaseTestCase):
    """Endings written straight onto a two-figure battle's board and log."""

    def setUp(self) -> None:
        self.owner = self.create_dm()
        self.battle = create_battle(self.owner, name="Pit", count=2, seed=1)
        self.loser, self.winner = self.battle.combatants.order_by("pk")

    def end(
        self,
        *events: tuple[str, str, dict],
        alive: bool = True,
        both: bool = False,
        rolled: tuple[BattleCombatant, ...] | None = None,
    ) -> None:
        """Put the loser down, with ``events`` as the log's last lines, after
        the turn's initiative.

        Args:
            events: Each line's type, actor and payload.
            alive: The loser is unconscious rather than dead.
            both: The winner is unconscious too.
            rolled: Who rolled initiative that turn; both where not given.
        """
        state = self.battle.state_json
        for entry in state["combatants"]:
            if entry["combatant_id"] == self.loser.pk:
                entry.update(alive=alive, conscious=False)
            elif both:
                entry.update(conscious=False)
        Battle.objects.filter(pk=self.battle.pk).update(
            state_json=state, status=Battle.STATUS_FINISHED, turn_number=3
        )
        self.battle.refresh_from_db()
        if rolled is None:
            rolled = (self.loser, self.winner)
        initiative = self.initiative(rolled)
        self.log([*initiative, *events], turn=3, first=100 - len(initiative))

    @staticmethod
    def initiative(rolled: tuple[BattleCombatant, ...]) -> list[tuple[str, str, dict]]:
        """A turn's initiative rolls, and the line of their order."""
        if not rolled:
            return []
        rolls = [
            (
                BattleEvent.ROLL,
                figure.display_name,
                {"purpose": "initiative", "total": 3},
            )
            for figure in rolled
        ]
        order = {"order": [figure.pk for figure in rolled]}
        return [*rolls, (BattleEvent.INFO, "", order)]

    def log(self, lines: list[tuple[str, str, dict]], turn: int, first: int) -> None:
        """Write ``lines`` as the log's from sequence ``first``, in ``turn``."""
        BattleEvent.objects.bulk_create(
            BattleEvent(
                battle=self.battle,
                turn=turn,
                phase=2,
                sequence=first + offset,
                event_type=event_type,
                actor=actor,
                payload=payload,
                message="",
            )
            for offset, (event_type, actor, payload) in enumerate(lines)
        )

    def line(self) -> str:
        """The loser's sentence."""
        return result_for(self.battle).fallen[0]

    def because(self, cause: str, state: str = STATES.unconscious) -> str:
        """The sentence expected of the loser."""
        return SAID.fallen_because.format(
            name=self.loser.display_name, state=state, cause=cause
        )

    def state_only(self, state: str = STATES.unconscious) -> str:
        """The loser's sentence with no cause."""
        return SAID.fallen.format(name=self.loser.display_name, state=state)

    def fall(self) -> tuple[str, str, dict]:
        """The engine's one line for a fall."""
        return (
            BattleEvent.STATUS,
            self.loser.display_name,
            {"unconscious": True, "chain": []},
        )

    def runaway(self, caught_from: int | None = None) -> list[tuple[str, str, dict]]:
        """A Runaway's beginning, and the drain that took the last mana."""
        name = self.loser.display_name
        begins = {"runaway_begins": True, "spell": SPELL, "original_cost": 2}
        if caught_from is not None:
            begins["caught_from"] = caught_from
        return [
            (BattleEvent.STATUS, name, begins),
            (
                BattleEvent.STATUS,
                name,
                {"runaway_drain": True, "spell": SPELL, "unconscious": True},
            ),
        ]

    def cast_damage(
        self, caster: BattleCombatant | None = None, spell: str = SPELL
    ) -> list[tuple[str, str, dict]]:
        """A spell landing on the loser, and the fall: the winner's, unless
        ``caster`` is given."""
        name = (caster or self.winner).display_name
        return [
            (BattleEvent.ROLL, name, {"purpose": "casting"}),
            (BattleEvent.ACTION, name, {"spell": spell, "casting_roll": 100}),
            (
                BattleEvent.DAMAGE,
                name,
                {"target": self.loser.pk, "chain": [100], "net": 5},
            ),
            self.fall(),
        ]

    def test_their_own_ball_bursting_on_them(self) -> None:
        self.end(*self.cast_damage(self.loser, BALL))
        self.assertEqual(
            self.line(), self.because(SAID.own_spell.format(spell=spell_name(BALL)))
        )

    def test_their_own_runaway(self) -> None:
        """Battle 26: the gauges are long, and the caster is down."""
        self.end(*self.runaway(), self.fall())
        self.assertEqual(
            self.line(), self.because(SAID.own_runaway.format(spell=spell_name(SPELL)))
        )
        self.assertEqual(
            result_for(self.battle).headline,
            SAID.winner.format(name=self.winner.display_name),
        )

    def test_a_runaway_caught_from_another(self) -> None:
        self.end(*self.runaway(caught_from=self.winner.pk), self.fall())
        self.assertEqual(
            self.line(),
            self.because(
                SAID.caught_runaway.format(
                    spell=spell_name(SPELL), name=self.winner.display_name
                )
            ),
        )

    def test_a_runaway_that_kills(self) -> None:
        self.end(
            *self.runaway(),
            self.fall(),
            (
                BattleEvent.STATUS,
                self.loser.display_name,
                {"runaway_death": True, "spell": SPELL},
            ),
            (BattleEvent.DEATH, self.loser.display_name, {"fatal_chain": []}),
            alive=False,
        )
        self.assertEqual(
            self.line(),
            self.because(SAID.own_runaway.format(spell=spell_name(SPELL)), STATES.dead),
        )

    def test_a_spell(self) -> None:
        """Named by its own casting roll, not by another cast of the turn."""
        another = (
            BattleEvent.ACTION,
            self.winner.display_name,
            {"spell": "blur", "casting_roll": 50},
        )
        roll, *rest = self.cast_damage()
        self.end(roll, another, *rest)
        self.assertEqual(
            self.line(),
            self.because(
                SAID.spell.format(
                    name=self.winner.display_name, spell=spell_name(SPELL)
                )
            ),
        )

    def test_what_the_figure_spent(self) -> None:
        self.end(
            (
                BattleEvent.STATUS,
                self.loser.display_name,
                {"fatigue": 0, "cost": 3, "reason": "running"},
            ),
            self.fall(),
        )
        self.assertEqual(
            self.line(),
            self.because(SAID.spent.format(cost=3, pool="fatigue", reason="running")),
        )

    def test_a_failed_survival_save_follows_what_felled_them(self) -> None:
        save = (
            BattleEvent.ROLL,
            self.loser.display_name,
            {"purpose": "survival", "saver": self.loser.pk},
        )
        death = (BattleEvent.DEATH, self.loser.display_name, {"fatal_chain": []})
        self.end(*self.cast_damage(), save, death, alive=False)
        spell = SAID.spell.format(
            name=self.winner.display_name, spell=spell_name(SPELL)
        )
        self.assertEqual(
            self.line(),
            self.because(SAID.failed_save_after.format(cause=spell), STATES.dead),
        )

    def test_a_failed_survival_save_alone(self) -> None:
        """The save names its figure by id, so a rename since is no bar."""
        self.end(
            (
                BattleEvent.ROLL,
                self.loser.display_name,
                {"purpose": "survival", "saver": self.loser.pk},
            ),
            (BattleEvent.DEATH, self.loser.display_name, {"fatal_chain": []}),
            alive=False,
        )
        self.assertEqual(self.line(), self.because(SAID.failed_save, STATES.dead))
        rename_combatant(self.battle.pk, self.loser.pk, "Someone Else")
        self.battle.refresh_from_db()
        self.loser.refresh_from_db()
        self.assertEqual(self.line(), self.because(SAID.failed_save, STATES.dead))

    def test_a_spell_that_ends_on_them_is_not_their_fall(self) -> None:
        self.end(
            *self.cast_damage(),
            (
                BattleEvent.STATUS,
                self.loser.display_name,
                {"spell": "shield", "ended": True, "unconscious": True},
            ),
        )
        self.assertIn(spell_name(SPELL), self.line())

    def test_pools_taken_from_the_records_since_leave_the_state_alone(self) -> None:
        self.end(
            *self.cast_damage(),
            (BattleEvent.INFO, "", {RESNAPSHOT_KEY: [self.loser.pk]}),
        )
        self.assertEqual(self.line(), self.state_only())

    def test_a_log_that_does_not_say(self) -> None:
        for name, events in {
            "nothing logged": [],
            "a fall with nothing before it": [self.fall()],
            "a runaway with no beginning": [self.runaway()[1], self.fall()],
            "damage with its rolls missing": [
                (
                    BattleEvent.DAMAGE,
                    self.winner.display_name,
                    {"target": self.loser.pk, "chain": None},
                ),
                self.fall(),
            ],
            "a cost from no pool": [
                (
                    BattleEvent.STATUS,
                    self.loser.display_name,
                    {"cost": 3, "reason": "running"},
                ),
                self.fall(),
            ],
            "a runaway of no spell": [
                self.runaway()[0],
                (
                    BattleEvent.STATUS,
                    self.loser.display_name,
                    {"runaway_drain": True},
                ),
                self.fall(),
            ],
            "damage with no roll": [
                (
                    BattleEvent.DAMAGE,
                    self.winner.display_name,
                    {"target": self.loser.pk, "chain": []},
                ),
                self.fall(),
            ],
        }.items():
            with self.subTest(name):
                BattleEvent.objects.filter(battle=self.battle).delete()
                self.end(*events)
                self.assertEqual(self.line(), self.state_only())

    def test_a_spell_the_canon_no_longer_holds(self) -> None:
        events = self.cast_damage()
        events[1][2]["spell"] = "no_such_spell"
        self.end(*events)
        self.assertEqual(self.line(), self.state_only())

    def test_a_turn_without_its_initiative_names_nobody(self) -> None:
        """Nothing ties the caster's name to a figure, so nobody is blamed."""
        self.end(*self.cast_damage(), rolled=())
        self.assertEqual(self.line(), self.state_only())

    def test_a_runaway_that_kills_a_caster_already_down(self) -> None:
        """The caster did not roll that turn, nor did another already down:
        whose Runaway it was says whose death it is."""
        self.battle = create_battle(self.owner, name="Three", count=3, seed=1)
        self.loser, self.winner, _other = self.battle.combatants.order_by("pk")
        name = self.loser.display_name
        self.end(
            (BattleEvent.STATUS, name, {"runaway_death": True, "spell": SPELL}),
            (BattleEvent.DEATH, name, {"fatal_chain": []}),
            alive=False,
            both=True,
            rolled=(self.winner,),
        )
        self.assertEqual(self.line(), self.state_only(STATES.dead))
        earlier = [*self.initiative((self.loser, self.winner)), self.runaway()[0]]
        self.log(earlier, turn=2, first=50)
        self.assertEqual(
            self.line(),
            self.because(SAID.own_runaway.format(spell=spell_name(SPELL)), STATES.dead),
        )
        # Another's Runaway of the same spell, begun where no name can be
        # told: either may be the one that killed.
        self.log([self.runaway()[0]], turn=1, first=10)
        self.assertEqual(self.line(), self.state_only(STATES.dead))

    def test_a_winner_renamed_since_is_named_as_they_are_now(self) -> None:
        """Was: the cause was dropped, the log's name being nobody's."""
        self.end(*self.cast_damage())
        rename_combatant(self.battle.pk, self.winner.pk, "Someone Else")
        self.battle.refresh_from_db()
        result = result_for(self.battle)
        self.assertEqual(result.headline, SAID.winner.format(name="Someone Else"))
        cause = SAID.spell.format(name="Someone Else", spell=spell_name(SPELL))
        self.assertEqual(result.fallen, (self.because(cause),))

    def test_a_name_passed_on_does_not_pass_on_the_fall(self) -> None:
        """The loser fell under one name and took another, and its old name
        went to the other figure, which is down too and whose own fall nobody
        explained: each keeps its own. Was: neither had a cause."""
        self.end(
            *self.runaway(),
            self.fall(),
            (
                BattleEvent.STATUS,
                self.winner.display_name,
                {"unconscious": True, "chain": []},
            ),
            both=True,
        )
        old_name = self.loser.display_name
        rename_combatant(self.battle.pk, self.loser.pk, "Someone Else")
        rename_combatant(self.battle.pk, self.winner.pk, old_name)
        self.battle.refresh_from_db()
        self.assertEqual(
            result_for(self.battle).fallen,
            (
                SAID.fallen_because.format(
                    name="Someone Else",
                    state=STATES.unconscious,
                    cause=SAID.own_runaway.format(spell=spell_name(SPELL)),
                ),
                SAID.fallen.format(name=old_name, state=STATES.unconscious),
            ),
        )

    def test_nobody_left_standing_is_a_draw(self) -> None:
        self.end(both=True)
        result = result_for(self.battle)
        self.assertEqual(result.headline, SAID.draw)
        self.assertEqual(len(result.fallen), 2)

    def test_a_stalemate_says_so_and_who_stands(self) -> None:
        Battle.objects.filter(pk=self.battle.pk).update(
            status=Battle.STATUS_STALEMATE, turns_without_progress=50
        )
        self.battle.refresh_from_db()
        result = result_for(self.battle)
        self.assertEqual(
            result.headline,
            SAID.stalemate.format(
                turns=50,
                names=listed([self.loser.display_name, self.winner.display_name]),
            ),
        )
        self.assertEqual(result.fallen, ())


@with_fixed_words
class ResultOnThePageTest(BaseTestCase):
    """What each surface is handed, at the moment of the ending and after."""

    def setUp(self) -> None:
        self.owner = self.create_dm()
        self.login_as(self.owner)

    def test_the_turn_that_ends_it_answers_with_the_result(self) -> None:
        battle = create_battle(self.owner, name="Pit", count=2, seed=2)
        url = reverse("battle:advance", args=[battle.pk])
        while True:
            payload = json.loads(self.client.post(url).content)
            if not payload["live"]:
                break
            self.assertEqual(payload[BATTLE_RESULT_HTML_KEY], "")
        battle.refresh_from_db()
        result = result_for(battle)
        self.assertInHTML(
            f'<p class="battle-result-headline">{result.headline}</p>',
            payload[BATTLE_RESULT_HTML_KEY],
        )
        self.assertInHTML(
            f"<li>{result.fallen[0]}</li>", payload[BATTLE_RESULT_HTML_KEY]
        )
        # A poll says the same.
        poll = json.loads(
            self.client.get(reverse("battle:state", args=[battle.pk])).content
        )
        self.assertEqual(poll[BATTLE_RESULT_HTML_KEY], payload[BATTLE_RESULT_HTML_KEY])
        # And a restart takes it back.
        restart_battle(battle.pk)
        poll = json.loads(
            self.client.get(reverse("battle:state", args=[battle.pk])).content
        )
        self.assertEqual(poll[BATTLE_RESULT_HTML_KEY], "")

    def test_the_page_opens_with_the_result(self) -> None:
        """The Game Master's Battle tab is held to it in gm/test_fight_verdict."""
        battle = fought(self.owner, count=2, seed=2)
        page = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(page.context["battle_result"], result_for(battle))

    def test_who_is_waited_for_is_said_only_while_it_is_fought(self) -> None:
        battle = create_battle(self.owner, name="Pit", count=2, seed=2)
        url = reverse("battle:detail", args=[battle.pk])
        shown = '<p class="control-lede" id="battle-players-lede">'
        self.assertContains(self.client.get(url), shown)
        Battle.objects.filter(pk=battle.pk).update(status=Battle.STATUS_FINISHED)
        page = self.client.get(url)
        self.assertNotContains(page, shown)
        self.assertContains(page, 'id="battle-players-lede" hidden')

    def test_a_battle_being_fought_is_not_searched_for_a_result(self) -> None:
        battle = create_battle(self.owner, name="Pit", count=2, seed=2)
        with (
            mock.patch("battle.profiles.view_of") as view_of,
            self.assertNumQueries(0),
        ):
            self.assertIsNone(result_of(battle))
        view_of.assert_not_called()
