"""What the expedition tests share: a Game Master, a party and an expedition."""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from html import unescape
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from battle.models import Battle
from battle.return_links import battle_address
from battle.services import create_battle
from bestiary.generation import catalog_queryset
from bestiary.models import Beast
from bestiary.translation import derive_pools, tier_for_stops
from characters import services as character_services
from characters.combat import MATRIX
from characters.constants import CHARACTER_ATTRIBUTE_FIELDS
from characters.models import Character
from common.prose_list import listed_in_words
from common.rolling import Roller, RollerDraws, RollRecord
from common.test_helpers import (
    BaseTestCase,
    FacesRoller,
    create_character,
    make_beast,
)
from common.wording import fixed_wording
from expeditions import (
    combat,
    due,
    encounter_checks,
    encounters,
    events,
    initiative,
    resolve,
    services,
    undo,
    workbench,
)
from expeditions.dice import HeldDie, KeptRolls, LowestFaces, Owed
from expeditions.figures import (
    ARMOUR_TIER,
    ATTACK_DAMAGE,
    ATTACK_FIELDS,
    ATTACK_NAME,
    ATTACK_WEAPON_CLASS,
    ATTACKS,
    NUMBER_LEASTS,
    SPECIAL_ABILITIES,
    block_mark,
)
from expeditions.models import (
    HELD_FOR_UNDO,
    KIND_FIGURE_VARIED,
    KIND_INITIATIVE_ROLLED,
    Encounter,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    RollDue,
    Seat,
)
from expeditions.refine import MAX_ATTACKS, WAS, attack_field
from expeditions.seating import DEFENDING, DODGING
from expeditions.views import DAYS_SEEN, DAYS_SEEN_TERRAIN
from expeditions.wording import ExpeditionsWording, words
from parties.models import Party, PartyMembership

#: Run under words in which each sentence is its own table and key, since the
#: shipped file is Spencer's to edit and no test pins its sentences.
with_fixed_wording = override_settings(
    EXPEDITIONS_WORDING=fixed_wording(ExpeditionsWording)
)


#: What the engine calls a roll for initiative.
INITIATIVE_PURPOSE = "initiative"


def without_colour(markup: str) -> str:
    """A log's markup with the elements that colour its outcomes (#551) taken
    off their words, to look for a line's words in it."""
    return re.sub(
        r'<span class="expedition-outcome is-\w+">(.*?)</span>', r"\1", markup
    )


@contextmanager
def survival_save_showing(*faces: int) -> Iterator[None]:
    """Have every survival save rolled inside the block show these dice, on
    the sheet's path or thrown for the dashboard to show.

    A save's own dice decide whether the character lives, so a test that
    goes on to do something with them afterwards names the dice: left to
    chance, it passes or fails with the roll.
    """
    real = character_services.roll_survival_save

    def rolled(character_id: int, **kwargs: Any):
        return real(character_id, roller=FacesRoller(*faces), **kwargs)

    throw = due._throw  # noqa: SLF001

    def thrown(die: due.DieDue, roller: Roller | None) -> list[int]:
        return throw(die, roller if die.save is None else FacesRoller(*faces))

    with (
        patch.object(character_services, "roll_survival_save", rolled),
        patch.object(due, "_throw", thrown),
    ):
        yield


def rolls_shown(expedition_id: int, viewer: Any, kind: str) -> dict[str, due.RollShown]:
    """Each roll of a set (``initiative`` or ``saves``) as a page just drawn
    for ``viewer`` would accept it, by fighter."""
    expedition = Expedition.objects.get(pk=expedition_id)
    drawn: due.RollSet | None = getattr(due.bench_drawn(expedition, viewer), kind)
    return {
        roll.row: due.RollShown(
            key=roll.key,
            total=roll.value,
            shown=roll.mark,
            asked=roll.sends[due.ASKED],
        )
        for roll in (() if drawn is None else drawn.rolls)
    }


def as_sent(roll: due.RollShown) -> dict[str, object]:
    """What a roll's Accept posts from the page that showed it."""
    return {
        due.KEY: roll.key,
        due.TOTAL: str(roll.total),
        due.SHOWN: roll.shown,
        due.ASKED: roll.asked,
    }


def first_catalog_beast() -> Beast:
    """A beast of the bestiary's own catalog: the first by name."""
    beast = catalog_queryset().order_by("name").first()
    assert beast is not None
    return beast


#: What the line of a change to somebody's pools keeps of their last survival
#: save when they have made none.
NO_SAVE = {services.LAST_SAVE_POOLS: "", services.LAST_SAVE_AT: None}


def as_the_form_sends(stats: dict[str, Any]) -> dict[str, str]:
    """A stat block as its Refine form posts it untouched: every number as
    the text its box holds, the armour tier, the special abilities, each
    attack's three boxes by its place, the spare attack's empty ones with
    the weapon class its list starts on, and the mark of the block the form
    was drawn from."""
    given = {name: str(stats[name]) for name in NUMBER_LEASTS}
    given[WAS] = block_mark(stats)
    given[ARMOUR_TIER] = stats[ARMOUR_TIER]
    given[SPECIAL_ABILITIES] = stats[SPECIAL_ABILITIES].strip()
    for place, attack in enumerate(stats[ATTACKS], start=1):
        for key in ATTACK_FIELDS:
            given[attack_field(place, key)] = attack[key].strip()
    if len(stats[ATTACKS]) < MAX_ATTACKS:
        spare = len(stats[ATTACKS]) + 1
        given[attack_field(spare, ATTACK_NAME)] = ""
        given[attack_field(spare, ATTACK_DAMAGE)] = ""
        given[attack_field(spare, ATTACK_WEAPON_CLASS)] = next(iter(MATRIX))
    return given


class _MiddleFaces(RollerDraws):
    """Draws whose every die lands on its middle face."""

    def _one_of(self, outcomes: int) -> int:
        if outcomes > 1:
            self._roller = FacesRoller(outcomes // 2 + 1)
        return super()._one_of(outcomes)


def _draws_for(roller: Roller, *, purpose: str) -> RollerDraws:
    """The site's draws, but those that vary a monster held to the middle."""
    if purpose == encounters.VARIATION_PURPOSE:
        return _MiddleFaces(roller, purpose=purpose)
    return RollerDraws(roller, purpose=purpose)


@contextmanager
def bestiary_numbers() -> Iterator[None]:
    """Hold the dice that vary a monster to the faces that give the
    bestiary's own numbers.

    A monster arrives varied (#598). For every number, the middle face of
    its die is the beast's own, so inside this a test knows what each one
    arrives with. Its dice are of no other roll's sequence: a pinned seed
    gives the tables and the checks what it did without them.
    """
    with patch.object(encounters, "RollerDraws", new=_draws_for):
        yield


def consistent_beast(**beast_fields: Any) -> Beast:
    """``make_beast``'s test beast, its pools and armour read off its
    attributes and stops as every catalog beast's are, so that the beast's
    own numbers are among those one of it can arrive with."""
    drawn = make_beast(save=False, **beast_fields)
    fatigue_pool, body_pool = derive_pools(
        {name: getattr(drawn, name) for name in CHARACTER_ATTRIBUTE_FIELDS}
    )
    return make_beast(
        **{
            "fatigue_pool": fatigue_pool,
            "body_pool": body_pool,
            "armour_tier": tier_for_stops(drawn.stops),
            **beast_fields,
        }
    )


def line_of_a_vary(
    figure: ExpeditionFigure, actor: Any, stats: dict[str, Any]
) -> ExpeditionEvent:
    """A figure varied by hand, and its line, as the dashboard wrote them
    before monsters arrived varied (#598) and the control went: nothing
    writes one now, and those on record are still read and undone."""
    before = dict(figure.stats)
    saved = services.save_on_record(figure)
    figure.stats = stats
    figure.save(update_fields=["stats"])
    return ExpeditionEvent.objects.create(
        expedition=figure.expedition,
        sequence=events.last_sequence(figure.expedition) + 1,
        kind=KIND_FIGURE_VARIED,
        message=f"{figure.display_name}: varied from the bestiary's {figure.species}",
        lines=["Stops: varied"],
        payload={
            encounters.PAYLOAD_FIGURE: figure.pk,
            services.PAYLOAD_BEFORE: before,
            services.PAYLOAD_AFTER: stats,
            encounters.PAYLOAD_ROLLS: [],
            **services.last_save_change(saved, figure),
        },
        undoable=True,
        created_by=actor,
    )


def keeping_nothing(line: ExpeditionEvent) -> ExpeditionEvent:
    """A line of a kind Undo has taken back since #592, as it was written
    before: without the key that tells one it can take back. Nothing writes one
    now, and Undo stops at those on record."""
    del line.payload[HELD_FOR_UNDO[line.kind]]
    line.undoable = False
    line.save(update_fields=["payload", "undoable"])
    return line


def press_undo(expedition_id: int, game_master: Any) -> ExpeditionEvent:
    """Undo, as a page just drawn asks for it: naming the line it says Undo
    would take back and, for a turn begun, the turn its question names.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Who presses it.
    """
    offered = undo.offer(Expedition.objects.get(pk=expedition_id))
    return undo.undo(
        expedition_id,
        game_master,
        offered.event.sequence if offered.event is not None else None,
        offered.into,
    )


def base_of(figure: ExpeditionFigure) -> Beast:
    """The catalog beast a figure was copied from, which the test expects
    to be there still."""
    assert figure.beast is not None
    return figure.beast


class ExpeditionTestCase(BaseTestCase):
    """A Game Master, a player with two characters in a party, an expedition.

    The expedition starts on the plains, as every new one does, under a world
    with no page of encounter checks: a day added is the plain tally and
    rolls nothing, so no test meets an encounter by chance. A test of the
    checks writes a page of its own (``test_day_encounters.ChecksPage``).
    """

    def setUp(self):
        super().setUp()
        no_checks = tempfile.TemporaryDirectory()
        self.addCleanup(no_checks.cleanup)
        unchecked = patch.object(encounter_checks, "GM_TOOLS_DIR", Path(no_checks.name))
        unchecked.start()
        self.addCleanup(unchecked.stop)
        self.game_master = self.create_dm(username="table-gm")
        self.player = self.create_player(username="table-player")
        self.party = Party.objects.create(name="The Grey Company", owner=self.player)
        self.kael = create_character(self.player, name="Kael")
        self.mira = create_character(self.player, name="Mira")
        for character in (self.kael, self.mira):
            PartyMembership.objects.create(party=self.party, character=character)
        # Kael's pool maxima, known because the factory's character is complete.
        self.fatigue, self.body = self.kael.pools()
        self.expedition = services.create_expedition(
            self.game_master, "Into the Hills", self.party
        )

    def url(self, name: str, *args: int, expedition: Expedition | None = None) -> str:
        """An expedition URL by its short name, for this expedition by default."""
        target = expedition or self.expedition
        return reverse(f"expeditions:{name}", args=[target.pk, *args])

    def shown_days(self) -> int:
        """The day count the dashboard shows now: what a change to the count
        is asked from (``seen_days``)."""
        return Expedition.objects.get(pk=self.expedition.pk).days_in_wilderness

    def shown_terrain(self) -> str:
        """The terrain the dashboard shows now: what every change on the
        days panel is asked from (``seen_terrain``)."""
        return Expedition.objects.get(pk=self.expedition.pk).terrain

    def shown(self) -> dict[str, Any]:
        """What a day count change is asked from, as the days service takes
        it: the count and the terrain the dashboard shows now."""
        return {"seen_days": self.shown_days(), "seen_terrain": self.shown_terrain()}

    def assert_refused(
        self, response: Any, refusal: str, redraw: tuple[str, ...] | None = None
    ) -> dict[str, Any]:
        """Hold a refusal's answer to its words and its shape.

        A rule's refusal is a 400 and draws nothing. A press from a page
        the record has left behind (``redraw`` given) is a 409 that draws
        exactly those panels again, so the page shows what is so.

        Returns:
            The answer, for what the panels drawn again must show.
        """
        answer = response.json()
        self.assertEqual(answer["error"], refusal)
        if redraw is None:
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("panels", answer)
        else:
            self.assertEqual(response.status_code, 409)
            self.assertIs(answer["success"], False)
            self.assertEqual(tuple(answer["panels"]), redraw)
        return answer

    def nothing_to_undo(self) -> None:
        """Every line so far taken back, so that Undo has none of them left."""
        self.expedition.events.filter(undone_at__isnull=True).update(
            undone_at=timezone.now()
        )

    def assert_undo_stops(self, line: ExpeditionEvent, said: str) -> None:
        """Undo is stopped at a line: the page says so before a press, asks
        nothing, and a press is refused in the same words with nothing written
        and nothing marked, so that Undo is there still."""
        line.refresh_from_db()
        marks = (line.undoable, line.payload)
        kinds_before = self.kinds()
        for _press in range(2):
            offered = undo.offer(Expedition.objects.get(pk=self.expedition.pk))
            self.assertEqual(
                (offered.event, offered.why_not, offered.question), (line, said, "")
            )
            with self.assertRaises(services.ExpeditionRefusal) as refused:
                press_undo(self.expedition.pk, self.game_master)
            self.assertEqual(str(refused.exception), said)
        line.refresh_from_db()
        self.assertIsNone(line.undone_at)
        self.assertEqual((line.undoable, line.payload), marks)
        self.assertEqual(self.kinds(), kinds_before)

    def shown_undo(self) -> int | None:
        """The line Undo would take back now, as the page names it: what an
        undo is asked from (``sequence``). ``None`` when it offers none."""
        offered, _why = undo.next_undo(Expedition.objects.get(pk=self.expedition.pk))
        return offered.sequence if offered is not None else None

    def initiative_shown(self, actor: Any = None) -> dict[str, due.RollShown]:
        """Each roll owed for the turn's initiative as a page just drawn for
        ``actor`` (the Game Master when not given) would accept it, by
        fighter."""
        return rolls_shown(self.expedition.pk, actor or self.game_master, "initiative")

    def saves_shown(self, actor: Any = None) -> dict[str, due.RollShown]:
        """Each survival save owed, likewise."""
        return rolls_shown(self.expedition.pk, actor or self.game_master, "saves")

    def initiative_sent(self) -> dict[str, list[dict[str, object]]]:
        """What Accept all posts from a page just drawn, each box as it was
        drawn."""
        return {
            due.SET_OF_ROLLS: [
                as_sent(roll) for roll in self.initiative_shown().values()
            ]
        }

    def roll_initiative_as_shown(
        self, roller: Roller | None = None, actor: Any = None
    ) -> ExpeditionEvent:
        """Press Accept all on the rolls the combat panel shows as owed for
        the turn's initiative.

        Args:
            roller: What throws them, in place of any thrown already; the
                site's own when not given.
            actor: Who presses it; the Game Master when not given.
        """
        by = actor or self.game_master
        if roller is not None:
            expedition = Expedition.objects.get(pk=self.expedition.pk)
            RollDue.objects.filter(
                key__in=[die.key for die in due._initiative_due(expedition)]  # noqa: SLF001
            ).delete()
            due.ensure(expedition, by, roller=NamedFor(roller, due.INITIATIVE_ROLL))
        return due.accept_all_initiative(
            self.expedition.pk, by, list(self.initiative_shown(by).values())
        )

    def set_initiative_as_shown(self, fighter: str, total: object) -> Any:
        """Set one fighter's initiative total from the order the panel shows."""
        expedition = Expedition.objects.get(pk=self.expedition.pk)
        return combat.set_initiative(
            self.expedition.pk,
            self.game_master,
            initiative.mark(initiative.of_turn(expedition)),
            fighter,
            total,
        )

    def undo_the_turn_s_initiative(self) -> None:
        """Take back the turn's initiative, which is the newest line Undo
        offers once it is rolled, so that Undo reaches the lines before it."""
        offered, _why = undo.next_undo(Expedition.objects.get(pk=self.expedition.pk))
        assert offered is not None
        self.assertEqual(offered.kind, KIND_INITIATIVE_ROLLED)
        undo.undo(self.expedition.pk, self.game_master, offered.sequence)

    def post_next_turn(self, turn: object) -> Any:
        """Begin the next turn over the wire, as :func:`begin_next_turn`
        does.

        Args:
            turn: The turn the page was showing.
        """
        standing = workbench.turn_standing(self.expedition)
        if standing.to_act:
            return self.post_json(
                self.url("end_turn"), {"turn": turn, "without": standing.mark}
            )
        return self.post_json(self.url("next_turn"), {"turn": turn})

    def post_days(self, body: dict[str, Any]) -> Any:
        """Post to the days endpoint as the days panel does, carrying the
        count and the terrain it shows."""
        return self.post_json(
            self.url("days"),
            {
                DAYS_SEEN: self.shown_days(),
                DAYS_SEEN_TERRAIN: self.shown_terrain(),
                **body,
            },
        )

    def stand(
        self,
        count: int = 1,
        *,
        expedition: Expedition | None = None,
        **beast_fields: Any,
    ) -> list[ExpeditionFigure]:
        """Stand ``count`` figures of a test beast on an expedition's dashboard.

        Through the service a Game Master's "add by name" calls, so the log
        holds its line. The beast is ``common.test_helpers.make_beast``'s,
        with ``beast_fields`` over its defaults; one of the same slug is used
        again. Each arrives with the beast's own numbers
        (:func:`bestiary_numbers`).
        """
        target = expedition or self.expedition
        slug = str(beast_fields.get("slug", "test-wolf"))
        beast = Beast.objects.filter(slug=slug).first() or consistent_beast(
            **beast_fields
        )
        with bestiary_numbers():
            event = encounters.add_beasts(
                target.pk, self.game_master, count=count, name=beast.slug
            )
        return list(
            ExpeditionFigure.objects.filter(
                encounter_id=event.payload[encounters.PAYLOAD_ENCOUNTER]
            )
        )

    def encounter_of(self, figure: ExpeditionFigure) -> Encounter:
        """The encounter a figure stands in, read fresh."""
        return Encounter.objects.get(pk=figure.encounter_id)

    def kinds(self, expedition: Expedition | None = None) -> list[str]:
        """The kinds in an expedition's log, oldest first."""
        target = expedition or self.expedition
        return list(target.events.values_list("kind", flat=True))


#: The battle's own dice, the same on every run.
BATTLE_SEED = 7


class LiveBoard(ExpeditionTestCase):
    """Puts characters on the board of a Game Master's battle."""

    def on_a_live_board(
        self, *characters: Character, name: str = "The Ford & the Mill"
    ) -> Battle:
        return create_battle(
            self.game_master,
            name=name,
            count=1,
            seed=BATTLE_SEED,
            character_ids=tuple(character.pk for character in characters),
        )

    def link_to(self, battle: Battle) -> str:
        """The dashboard's link to a battle, which says where it leads back."""
        address = battle_address(battle.pk, self.expedition.pk)
        return f'<a href="{address}">{escape(battle.name)}</a>'

    def refusal_of(self, name: str) -> str:
        return words().refusals.in_a_live_fight.format(name=name)


def nobody_standing(generate: str | None = None) -> str:
    """What the monsters panel says with nobody standing: it names the
    encounters panel's generate button.

    Args:
        generate: The button's label as a page drew it; its configured words
            (``encounters_panel.roll_button``) when not given.

    Returns:
        The line, filled.
    """
    label = words().encounters_panel.roll_button if generate is None else generate
    return words().monsters_panel.none.format(generate=label)


class ControlsReading(ExpeditionTestCase):
    """Reads a panel's controls off the dashboard, as the Game Master: each
    control's opening tag and the line that says what is wanting where it is
    left out (``control-why``, #582), by the ids in :attr:`WHY`."""

    #: Each control's id, and the id of the line that says what is wanting.
    WHY: ClassVar[dict[str, str]] = {}

    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def drawn_page(self) -> str:
        """The dashboard as the Game Master is shown it."""
        return self.client.get(self.url("dashboard")).content.decode()

    def button(self, page: str, control: str) -> str:
        """The control's opening tag."""
        found = re.search(rf'<button[^>]*id="{control}"[^>]*>', page)
        assert found is not None, control
        return found.group(0)

    def why(self, page: str, control: str) -> tuple[bool, str]:
        """Whether the control's reason is hidden, and what it says."""
        found = re.search(
            rf'<p class="control-why" id="{self.WHY[control]}"([^>]*)>(.*?)</p>',
            page,
            re.S,
        )
        assert found is not None, control
        return "hidden" in found.group(1), unescape(found.group(2)).strip()

    def form(self, page: str, form_id: str) -> str:
        """A form's opening tag, as drawn."""
        found = re.search(rf'<form[^>]*id="{form_id}"[^>]*>', page, re.S)
        assert found is not None, form_id
        return found.group(0)

    def assert_there(self, page: str, control: str) -> None:
        """The control is on the page to be pressed, and no line says why it
        is not."""
        self.assertNotRegex(self.button(page, control), " (disabled|hidden)")
        if control in self.WHY:
            self.assertNotIn(f'id="{self.WHY[control]}"', page)

    def assert_left_out(self, page: str, control: str, why: str = "") -> None:
        """The control is not on the page at all; ``why`` stands in its
        place, where it has a line."""
        self.assertNotIn(f'id="{control}"', page)
        if control in self.WHY:
            self.assertEqual(self.why(page, control), (False, why))

    def assert_on(self, page: str, control: str) -> None:
        """The button beside a box may be pressed, and its reason is put
        away."""
        self.assertNotRegex(self.button(page, control), " (disabled|hidden)")
        self.assertIn(
            f'aria-describedby="{self.WHY[control]}"', self.button(page, control)
        )
        self.assertEqual(self.why(page, control), (True, ""))

    def assert_off(self, page: str, control: str, why: str) -> None:
        """The button beside a box is away, ``why`` under it: hidden, with
        the room it takes kept, and disabled, so that Enter in the box sends
        nothing."""
        self.assertIn(" hidden disabled", self.button(page, control))
        self.assertIn(
            f'aria-describedby="{self.WHY[control]}"', self.button(page, control)
        )
        self.assertEqual(self.why(page, control), (False, why))


def waits_for_initiative() -> str:
    """What the workbench says while rolls for initiative wait to be accepted
    and nobody has been chosen."""
    said = words().workbench
    return said.waits_for_initiative.format(next_actor=said.next_actor_button)


def response_wanted(target: str, *stances: str) -> str:
    """What the workbench says while an attack waits for the target's
    response, every other choice made.

    Args:
        target: Whose response, by name.
        stances: What they can choose besides None.
    """
    said = words().workbench
    labels = {DEFENDING: said.response_defending, DODGING: said.response_dodging}
    named = [said.response_none, *(labels[stance] for stance in stances)]
    return said.choose_response_first.format(
        target=target,
        responses=listed_in_words(named, and_word=words().day_encounters.faces_or_word),
    )


def begin_next_turn(
    expedition_id: int, game_master: Any, seen: object
) -> ExpeditionEvent:
    """Begin the next turn as the page would have the Game Master do it: Next
    turn once everybody who can act has acted, else End turn, its question
    naming those who have not answered yes.

    Args:
        expedition_id: The expedition's primary key.
        game_master: Who presses it.
        seen: The turn the page was showing.
    """
    standing = workbench.turn_standing(Expedition.objects.get(pk=expedition_id))
    if standing.to_act:
        return combat.end_turn(expedition_id, game_master, seen, standing.mark)
    return combat.next_turn(expedition_id, game_master, seen)


def pair(expedition_id: int, attacker: str, target: str) -> Pairing:
    """Set one fighter against another, written straight to the table for a
    test to stand on, as the workbench's first die leaves it
    (``expeditions.workbench._commit``): each seat made if the fighter has
    none, and the range of the pairing the other way round taken, since the
    two share a distance. Nothing is refused: the test sets what it needs.

    Args:
        expedition_id: The expedition's primary key.
        attacker: The attacker as the page names them (``member-7``).
        target: The target, the same way.
    """
    expedition = Expedition.objects.get(pk=expedition_id)
    seats = []
    for ref in (attacker, target):
        member, figure = combat.fighter_named(expedition, ref)
        seat, _made = (
            Seat.objects.get_or_create(
                figure=figure, defaults={"expedition": expedition}
            )
            if figure is not None
            else Seat.objects.get_or_create(expedition=expedition, member=member)
        )
        seats.append(seat)
    reverse = Pairing.objects.filter(attacker=seats[1], target=seats[0]).first()
    return Pairing.objects.create(
        expedition=expedition,
        attacker=seats[0],
        target=seats[1],
        range_hexes=None if reverse is None else reverse.range_hexes,
    )


def set_facts(
    pairing_id: int, *, arc: str, range_hexes: object, modifier: object
) -> Pairing:
    """Write a pairing's arc, range and modifier straight to the table for a
    test to stand on, as the workbench's first die leaves them, read as the
    workbench reads them off its form (``combat.parse_range``,
    ``combat.parse_modifier``). The range goes to the pairing the other way
    round too, since the two share a distance.
    """
    pairing = Pairing.objects.get(pk=pairing_id)
    pairing.arc = arc
    pairing.range_hexes = combat.parse_range(range_hexes)
    pairing.modifier = combat.parse_modifier(modifier)
    pairing.save(update_fields=["arc", "range_hexes", "modifier"])
    reverse = combat.reverse_of(pairing)
    if reverse is not None and reverse.range_hexes != pairing.range_hexes:
        reverse.range_hexes = pairing.range_hexes
        reverse.save(update_fields=["range_hexes"])
    return pairing


def resolve_pairing(
    expedition_id: int,
    actor: Any,
    pairing_id: int,
    letter: str | None = None,
    *,
    roller: Roller,
) -> ExpeditionEvent:
    """Resolve one action of a pairing's attacker on the dice ``roller``
    throws, through the resolving the workbench's Resolve ends in
    (``expeditions.resolve.resolve_action``), with the row locked as it
    holds it: what a blow does, tested apart from the workbench's choices
    (its one action a turn among them).

    Args:
        letter: The engine's letter for the option, or ``None`` for the
            paired attack.
    """
    with services.locked(expedition_id, actor) as expedition:
        combat.clear_departed(expedition, actor)
        return resolve.resolve_action(
            expedition,
            actor,
            resolve.pairing_of(expedition, pairing_id),
            letter,
            KeptRolls(roller),
        )


def state_on_the_workbench(
    expedition_id: int,
    actor: Any,
    pairing_id: int,
    total: int,
    *,
    held: object = None,
    asked: object = None,
) -> ExpeditionEvent | Owed:
    """Type one total thrown at the table into the workbench for a
    pairing's paired attack, as a Game Master at a page just drawn would:
    the attack chosen (:func:`ready_on_the_workbench`), the die held
    (:func:`hold_total`), and the action written once every die is in
    (``workbench.resolve_chosen``), as ``due.accept`` does.

    Args:
        held: How many dice the page shows as held; the workbench's count
            when not given.
        asked: The roll the page asks for; the workbench's when not given.

    Returns:
        The action's line once every die is in; else the roll owed next.
    """
    read = ready_on_the_workbench(expedition_id, actor, pairing_id)
    exchange = read.exchange
    read = hold_total(
        expedition_id,
        actor,
        read.mark,
        total,
        len(exchange.stated) if held is None and exchange else held,
        exchange.asked_mark if asked is None and exchange else asked,
    )
    exchange = read.exchange
    assert exchange is not None
    if not exchange.complete:
        assert exchange.owed is not None
        return exchange.owed
    return workbench.resolve_chosen(
        expedition_id, actor, read.mark, len(exchange.stated), exchange.asked_mark
    )


def hold_total(
    expedition_id: int,
    actor: Any,
    seen: object,
    total: int,
    held: object,
    asked: object,
) -> workbench.WorkbenchReading:
    """Hold one total typed in (``workbench.hold_die``), whatever the site
    threw for it. Held as the last die it leaves the action unwritten, for a
    test to look at the dice that wait."""
    return workbench.hold_die(expedition_id, actor, seen, HeldDie(total), held, asked)


def roll_and_hold(
    expedition: Expedition, actor: Any, roller: Roller
) -> workbench.WorkbenchReading:
    """Roll every die the workbench's attack still owes and hold each with
    its faces, the action not written."""
    read = workbench.reading(expedition, actor)
    while read.exchange is not None and read.exchange.owed is not None:
        owed = read.exchange.owed
        record = roller.roll(owed.dice, purpose=owed.purpose)
        read = workbench.hold_die(
            expedition.pk,
            actor,
            read.mark,
            HeldDie(sum(record.faces), tuple(record.faces)),
            len(read.exchange.stated),
            read.asked_mark,
        )
    return read


class NamedFor(Roller):
    """Hands a named roller to one part of what a page throws, and to
    nothing else: the die its workbench owes, the rolls owed for initiative
    or the survival saves (:mod:`expeditions.due`). The other parts' dice
    each show their lowest face, so a test names the dice it is about."""

    def __init__(self, named: Roller, kind: str) -> None:
        super().__init__()
        self._named = named
        self._kind = kind
        self._other = LowestFaces()

    def roll(self, specification: str, *, purpose: str, **asked: Any) -> RollRecord:
        """Answer from the named roller, or with the lowest face."""
        kind = {
            INITIATIVE_PURPOSE: due.INITIATIVE_ROLL,
            words().roll.save_purpose: due.SAVE_ROLL,
        }.get(purpose, due.WORKBENCH_ROLL)
        roller = self._named if kind == self._kind else self._other
        return roller.roll(specification, purpose=purpose, **asked)


def bench_as_shown(
    expedition: Expedition, actor: Any, roller: Roller | None = None
) -> tuple[due.BenchShown, int]:
    """What a page just drawn shows of the workbench and the roll it asks
    for, thrown by ``roller`` if it has not been; and the number showing."""
    read = workbench.reading(expedition, actor)
    # The workbench's roll comes before any owed for initiative.
    proposal, *_for_initiative = due.ensure(
        expedition,
        actor,
        roller=None if roller is None else NamedFor(roller, due.WORKBENCH_ROLL),
    )
    assert read.exchange is not None
    return (
        due.BenchShown(
            seen=read.mark,
            held=len(read.exchange.stated),
            asked=read.asked_mark,
            key=proposal.key,
            shown=due.proposal_mark(proposal),
        ),
        due.shown_total(proposal),
    )


def accept_all(
    expedition: Expedition, actor: Any, roller: Roller | None = None
) -> ExpeditionEvent:
    """Press Accept all on a page just drawn: the roll showing taken, and
    every die that follows thrown by the same roller."""
    page, showing = bench_as_shown(expedition, actor, roller)
    return due.accept_all(expedition.pk, actor, page, showing, roller=roller)


def accept_form(bench: str) -> str:
    """The form of the workbench's roll that Accept and Accept all send."""
    drawn = re.search(
        r'<form[^>]*id="expedition-workbench-roll-accept-form".*?</form>', bench, re.S
    )
    assert drawn is not None, "the workbench asks for no roll"
    return drawn.group(0)


def ready_on_the_workbench(
    expedition_id: int, actor: Any, pairing_id: int
) -> workbench.WorkbenchReading:
    """Make a pairing's paired attack the workbench's choice, as a Game
    Master at a page just drawn would: the pairing selected and the attack
    its line prices chosen, with the target's stance as their response (no
    response when they hold none), unless the workbench has them already.
    Nothing is held or written.

    Returns:
        The workbench read after the last choice.
    """
    expedition = Expedition.objects.get(pk=expedition_id)
    read = workbench.reading(expedition, actor)
    pairing = Pairing.objects.get(pk=pairing_id)
    chosen = (read.actor, read.target) == (
        combat.seat_ref(pairing.attacker),
        combat.seat_ref(pairing.target),
    )
    if not chosen:
        read = workbench.choose(
            expedition_id, actor, read.mark, {workbench.PAIRING: str(pairing_id)}
        )
    if read.held:
        # The choices are locked while dice are held for them.
        return read
    if not read.letter and read.exchange is not None and read.exchange.priced_letter:
        read = workbench.choose(
            expedition_id,
            actor,
            read.mark,
            {workbench.LETTER: read.exchange.priced_letter},
        )
    if read.letter and not read.response:
        read = workbench.choose(
            expedition_id,
            actor,
            read.mark,
            {workbench.RESPONSE: workbench.RESPONSE_NONE},
        )
    return read


def start_over(expedition_id: int, actor: Any, pairing_id: int) -> bool:
    """Start a pairing's stated dice over, as a page just drawn would:
    saying the dice it shows as held."""
    pairing = Pairing.objects.filter(pk=pairing_id).first()
    seen = combat.stated_mark(pairing.stated) if pairing is not None else ""
    return combat.start_over(expedition_id, actor, pairing_id, seen)


def roll_fighter_save(
    expedition_id: int, actor: Any, fighter: str, *, roller: Roller | None = None
) -> ExpeditionEvent:
    """Throw the survival save a fighter owes, in place of any thrown
    already, and accept it as a page just drawn shows it.

    Args:
        expedition_id: The expedition's primary key.
        actor: Who presses Accept.
        fighter: Whose save, as the page names them. One who owes none is
            pressed for all the same, as from a page out of step.
        roller: What throws the dice; the site's own when not given.
    """
    expedition = Expedition.objects.get(pk=expedition_id)
    RollDue.objects.filter(
        key__in=[
            die.key
            for die in due._saves_due(expedition)  # noqa: SLF001
            if die.fighter == fighter
        ]
    ).delete()
    if roller is not None:
        due.ensure(expedition, actor, roller=NamedFor(roller, due.SAVE_ROLL))
    owed = rolls_shown(expedition_id, actor, "saves")
    return due.accept_save(
        expedition_id, actor, owed.get(fighter, due.RollShown("", 0, "", ""))
    )


def roll_member_save(expedition_id: int, actor: Any, character_id: int):
    """:func:`roll_fighter_save` for a party member."""
    return roll_fighter_save(expedition_id, actor, combat.member_ref(character_id))
