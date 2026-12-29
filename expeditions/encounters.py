"""Encounters and monsters on the adventure dashboard (issue #427).

Nothing here is made up. An encounter is rolled on the site's own wilderness
tables (:func:`encounters.generation.generate_encounter`) with the site's
roller, a monster is a copy of a bestiary beast's numbers
(:func:`expeditions.figures.stats_of`) varied as it arrives, and that
variation and a random pick are the bestiary generator's own
(:func:`bestiary.generation.varied_fields`,
:func:`~bestiary.generation.pick_base`), drawn with the same roller
(:class:`common.rolling.RollerDraws`). A person, whether a head of a band
the canon's group tables split or one added by hand for a calling, is a
character the battle app's generator rolls with that roller
(:func:`_stand_person`). Every roll and every change is written to the
expedition's log as it happens, and every die is kept in its event.

As in :mod:`expeditions.services`, every function that changes anything takes
the acting account and refuses one that is not a Game Master or an admin, and
holds the expedition's row locked while it works.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db.models import Prefetch
from django.utils import timezone

from battle.generation import ARCHETYPES, generate_character
from battle.models import Battle
from battle.refusal_words import refusal_words as battle_refusal_words
from battle.services import numbered_name
from battle.views import COMBATANT_NAME_PATTERN
from bestiary.generation import (
    DIFFICULTY_BANDS,
    catalog_queryset,
    in_band,
    pick_base,
    varied_fields,
)
from bestiary.models import CATEGORY_CHOICES, Beast
from characters import services as character_services
from characters.constants import CORE_ATTRIBUTE_FIELDS
from characters.models import Character, CurrentCondition
from characters.services import MAX_POOL_DAMAGE
from common.rolling import Roller, RollerDraws, RollRecord, roll_payload
from encounters.generation import TERRAINS, GeneratedEncounter, generate_encounter
from gm.foe_people import FOE_NAME_MAX_LENGTH, PersonFoe, person_foe

from .dice import dice_in_words
from .events import record_event
from .figures import (
    ARMOUR_TIER,
    BODY_POOL,
    FATIGUE_POOL,
    MOVEMENT,
    NUMBER_LEASTS,
    SIZE_HEXES,
    STOPS,
    AttributeReading,
    attribute_readings,
    block_mark,
    stats_of,
    validate_stats,
)
from .groups import GroupComposition, compose_group
from .kept import figure_rows, keep, table_rows
from .models import (
    FIGURE_NAME_MAX_LENGTH,
    KIND_BEASTS_ADDED,
    KIND_ENCOUNTER_CLEARED,
    KIND_ENCOUNTER_ROLLED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REMOVED,
    KIND_FIGURE_RENAMED,
    KIND_PEOPLE_ADDED,
    Encounter,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Seat,
)
from .payload_keys import KEPT, UNDO_KNOWS_IT
from .seating import Fall, NotSeated, fall_of, fall_of_the_dead, figure_ref, seated
from .services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    PAYLOAD_CHARACTER,
    PAYLOAD_CLOSED,
    PAYLOAD_FIGURE,
    ExpeditionRefusal,
    characters_of,
    close_fights,
    damage_columns,
    last_save_change,
    leave_table,
    live_fights,
    lock_everybody,
    locked,
    open_fights,
    pairings_at_the_table,
    retire_generated,
    retire_people,
    save_on_record,
    weapon_in_hand_name,
)
from .wording import words

#: The fewest and the most figures one "add by hand" stands on the
#: dashboard at once.
MIN_ADDED_AT_ONCE = 1
MAX_ADDED_AT_ONCE = 30

#: The kinds of beast a random pick may be asked for, by the bestiary's key.
CATEGORIES: frozenset[str] = frozenset(key for key, _label in CATEGORY_CHOICES)

#: What an event's payload holds, beside the before and after of a change.
PAYLOAD_ENCOUNTER = "encounter_id"
PAYLOAD_FIGURES = "figure_ids"
PAYLOAD_ROLLS = "rolls"
#: Whether removing a person's figure deleted their generated character too.
PAYLOAD_CHARACTER_RETIRED = "character_deleted"
#: The generated characters clearing an encounter deleted, by primary key.
PAYLOAD_CHARACTERS_RETIRED = "characters_deleted"
#: The damage columns a pool set's payload holds before and after.
FATIGUE_DAMAGE = "fatigue_damage"
BODY_DAMAGE = "body_damage"


def _capitalised(word: str) -> str:
    """A table's or a terrain's name as a line begins with it."""
    return word[:1].upper() + word[1:]


def chain_lines(rolled: GeneratedEncounter) -> list[str]:
    """The rolls that led to an encounter, one line each, in the order rolled.

    Each table consulted is one roll and one line, and the row's own dice for
    how many appeared, when it has any, are the last.

    Args:
        rolled: The encounter as the generator resolved it.
    """
    said = words().log
    lines = [
        said.table_roll.format(
            table=_capitalised(step.table),
            dice=dice_in_words(record.specification),
            roll=record.total,
            entry=step.entry_name,
        )
        for step, record in zip(rolled.steps, rolled.rolls, strict=False)
    ]
    for record in rolled.rolls[len(rolled.steps) :]:
        lines.append(
            said.count_roll.format(
                dice=dice_in_words(record.specification),
                faces=", ".join(str(face) for face in record.faces),
                total=record.total,
            )
        )
    return lines


def taken_names(expedition: Expedition) -> set[str]:
    """The names of the figures standing on the dashboard now."""
    return set(
        ExpeditionFigure.objects.filter(
            expedition=expedition, encounter__cleared_at__isnull=True
        ).values_list("display_name", flat=True)
    )


def _free_names(species: str, count: int, taken: set[str]) -> list[str]:
    """``count`` names for new figures of one species, none already standing.

    Numbered as the board numbers its repeats (``battle.services
    .numbered_name``): the first keeps the bare name and the rest count up,
    passing over any name a figure on the dashboard has.
    """
    names: list[str] = []
    occurrence = 0
    while len(names) < count:
        occurrence += 1
        name = numbered_name(species, occurrence)
        if name not in taken:
            names.append(name)
    return names


def _arrival_stats(beast: Beast, draws: RollerDraws) -> dict[str, Any]:
    """The stat block one monster of ``beast`` arrives with (#598).

    A copy of the beast's numbers with those the bestiary varies drawn again
    by its own arithmetic (:func:`bestiary.generation.varied_fields`): one
    die for each number that has more than one value it could come to.

    Args:
        beast: The catalog beast.
        draws: The site's dice, which keep every die thrown.

    Raises:
        StatsInvalid: The block is not one a figure may be stored with.
    """
    stats = {**stats_of(beast), **varied_fields(beast, draws)}
    validate_stats(stats)
    return stats


def _stand(
    expedition: Expedition,
    encounter: Encounter,
    beast: Beast,
    count: int,
    draws: RollerDraws,
) -> list[ExpeditionFigure]:
    """Stand ``count`` figures of ``beast`` in ``encounter``, each with its
    own numbers, varied from the beast's (:func:`_arrival_stats`)."""
    names = _free_names(beast.name, count, taken_names(expedition))
    return ExpeditionFigure.objects.bulk_create(
        ExpeditionFigure(
            expedition=expedition,
            encounter=encounter,
            beast=beast,
            species=beast.name,
            display_name=name,
            stats=_arrival_stats(beast, draws),
        )
        for name in names
    )


def group_lines(composition: GroupComposition) -> list[str]:
    """The rolls that made a band, one line each: its strength, then each
    other head in the order rolled."""
    said = words().log
    strength_roll, *member_rolls = composition.rolls
    leader, *others = composition.members
    lines = [
        said.group_strength.format(
            dice=dice_in_words(strength_roll.specification),
            roll=strength_roll.total,
            strength=composition.strength,
            leader=leader.role,
        )
    ]
    lines += [
        said.group_member.format(
            dice=dice_in_words(record.specification),
            roll=record.total,
            role=member.role,
        )
        for record, member in zip(member_rolls, others, strict=True)
    ]
    return lines


def _stand_person(
    expedition: Expedition,
    encounter: Encounter,
    actor: Any,
    roller: Roller,
    *,
    name: str,
    archetype: str,
    index: int,
    people_names: set[str],
) -> ExpeditionFigure:
    """Stand one person: a real generated character and the figure for them.

    The character is the battle app's own
    (:func:`battle.generation.generate_character`, as the board's and the
    AI-Game Master's people are): its attributes and then its name rolled
    with ``roller``, the archetype's gear dealt from the catalog, unplayed,
    private, and the Game Master's who asked. The figure links to it and has no stat block.

    Args:
        expedition: The expedition, its row locked by the caller.
        encounter: The encounter the person stands in.
        actor: The Game Master the character belongs to.
        roller: What rolls the character's own dice.
        name: What the page calls the figure, free on this dashboard.
        archetype: One of :data:`battle.generation.ARCHETYPES`.
        index: Which of this archetype they are among those standing now,
            from 0: it varies the weapon skill, as it does for the board's
            generated fighters.
        people_names: The generated names already given in this encounter,
            added to here, so no two of its people share one.
    """
    person = generate_character(
        actor,
        expedition.name,
        index,
        archetypes=(archetype,),
        # Their own name is drawn with the site's dice too (Spencer: every
        # roll goes through the code and the tables), after their numbers.
        rng=RollerDraws(roller, purpose=PERSON_NAME_PURPOSE),
        used_names=people_names,
        stats_roller=roller,
    )
    people_names.add(person.display_name)
    figure = ExpeditionFigure(
        expedition=expedition,
        encounter=encounter,
        character=person.character,
        species=person.display_name,
        display_name=name,
        stats=None,
    )
    figure.save()
    return figure


def _stand_group(
    expedition: Expedition,
    encounter: Encounter,
    composition: GroupComposition,
    actor: Any,
    roller: Roller,
    draws: RollerDraws,
) -> list[ExpeditionFigure]:
    """Stand each head of a band the group tables made.

    A head that fights as a bestiary beast is a monster, as any other is. A
    head that fights as a person is a real generated character
    (:func:`_stand_person`). Each is named by its role, numbered as figures
    are.
    """
    taken = taken_names(expedition)
    people_names: set[str] = set()
    of_each_archetype: dict[str, int] = {}
    figures = []
    for member in composition.members:
        (name,) = _free_names(member.role, 1, taken)
        taken.add(name)
        pointer = member.fights_as
        if pointer.beast_slug is not None:
            beast = catalog_queryset().get(slug=pointer.beast_slug)
            figure = ExpeditionFigure(
                expedition=expedition,
                encounter=encounter,
                beast=beast,
                species=beast.name,
                display_name=name,
                stats=_arrival_stats(beast, draws),
            )
            figure.save()
        else:
            assert pointer.archetype is not None
            index = of_each_archetype.get(pointer.archetype, 0)
            of_each_archetype[pointer.archetype] = index + 1
            figure = _stand_person(
                expedition,
                encounter,
                actor,
                roller,
                name=name,
                archetype=pointer.archetype,
                index=index,
                people_names=people_names,
            )
        figures.append(figure)
    return figures


def _catalog_beast(entry_name: str, slug: str) -> Beast:
    """The catalog beast an encounter row names.

    Raises:
        Beast.DoesNotExist: The row names a slug the catalog does not have:
            a fault in the tables, which ``encounters``' own drift guard
            keeps from being merged, so it is raised saying which row.
    """
    try:
        return catalog_queryset().get(slug=slug)
    except Beast.DoesNotExist as missing:
        raise Beast.DoesNotExist(
            f"encounter table row {entry_name!r} names beast slug {slug!r}, "
            "which is not in the catalog"
        ) from missing


def roll_encounter(expedition_id: int, actor: Any, terrain: str) -> ExpeditionEvent:
    """Roll an encounter on the wilderness tables and stand what it names.

    The tables are rolled with the site's roller. A row the bestiary has a
    beast for adds that many figures. A band of people the canon's group
    tables have a section for (:mod:`expeditions.groups`) is split by them,
    on the same roller: its strength, its leader and each other head, each a
    figure. Any other row (a creature of the campaign's own, a band the
    tables lack) is recorded with its count and its note and adds no figure.
    The terrain is a one-off choice: the expedition stays in its own, the
    one its days are checked in, which only the days panel sets (#490).

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        terrain: One of :data:`encounters.generation.TERRAINS`.

    Returns:
        The log line, with the chain of rolls under it.

    Raises:
        ExpeditionRefusal: ``terrain`` is not one the tables have.
    """
    if terrain not in TERRAINS:
        raise ExpeditionRefusal(words().refusals.unknown_terrain)
    with locked(expedition_id, actor) as expedition:
        return roll_encounter_on(expedition, actor, terrain)


def roll_encounter_on(
    expedition: Expedition, actor: Any, terrain: str
) -> ExpeditionEvent:
    """:func:`roll_encounter` on an expedition its caller has locked.

    The one way an encounter is rolled: "Generate encounter" calls it, and so
    does a day added whose check met one (:mod:`expeditions.days`). The
    encounter is dated by the day count the expedition holds.

    Args:
        expedition: The expedition, locked by the caller
            (:func:`expeditions.services.locked`).
        actor: The account making the change.
        terrain: One of :data:`encounters.generation.TERRAINS`.

    Returns:
        The log line, with the chain of rolls under it.
    """
    # One roller for the whole encounter: the tables, then the band's
    # make-up, then its people's own dice. Every die it throws is kept.
    rolls: list[RollRecord] = []
    roller = Roller(on_roll=rolls.append)
    rolled = generate_encounter(terrain, roller=roller)
    entry = rolled.entry
    chain = chain_lines(rolled)
    composition = None
    if entry.beast_slug is None:
        composition = compose_group(entry.name, rolled.count or 1, roller)
    if composition is not None:
        chain += group_lines(composition)
    encounter = Encounter.objects.create(
        expedition=expedition,
        terrain=terrain,
        entry_name=entry.name,
        count=rolled.count,
        note=entry.note or "",
        chain=chain,
        stood_figures=entry.beast_slug is not None or composition is not None,
        strength=composition.strength if composition is not None else "",
        day=expedition.days_in_wilderness,
        created_by=actor,
    )
    figures: list[ExpeditionFigure] = []
    draws = RollerDraws(roller, purpose=VARIATION_PURPOSE)
    if entry.beast_slug is not None:
        beast = _catalog_beast(entry.name, entry.beast_slug)
        figures = _stand(expedition, encounter, beast, rolled.count or 1, draws)
    elif composition is not None:
        figures = _stand_group(expedition, encounter, composition, actor, roller, draws)
    return record_event(
        expedition,
        KIND_ENCOUNTER_ROLLED,
        actor=actor,
        payload={
            PAYLOAD_ENCOUNTER: encounter.pk,
            PAYLOAD_FIGURES: [figure.pk for figure in figures],
            PAYLOAD_ROLLS: roll_payload(rolls),
        },
        lines=chain,
        within=_varied_said(draws),
        terrain=terrain,
        entry=entry.name,
        count=rolled.count_label,
    )


#: What each draw through the site's roller is for, as its record says.
RANDOM_BEAST_PURPOSE = "random beast"
PERSON_NAME_PURPOSE = "person's name"
VARIATION_PURPOSE = "variation"


def _varied_said(draws: RollerDraws) -> str:
    """What an encounter's line is said within: that its monsters' numbers
    were varied, said once for them all; ``""`` when no die was thrown to
    vary any."""
    return words().log.numbers_varied if draws.records else ""


def _beast_by_name(name: str) -> Beast:
    """The catalog beast of a name, or of a slug.

    Raises:
        ExpeditionRefusal: The bestiary has no such beast.
    """
    try:
        return pick_base(name=name)
    except (Beast.DoesNotExist, Beast.MultipleObjectsReturned):
        raise ExpeditionRefusal(
            words().refusals.unknown_beast.format(name=name)
        ) from None


def _check_count(count: int) -> None:
    """Hold how many are added at once to its range.

    Raises:
        ExpeditionRefusal: Below :data:`MIN_ADDED_AT_ONCE` or above
            :data:`MAX_ADDED_AT_ONCE`.
    """
    if not MIN_ADDED_AT_ONCE <= count <= MAX_ADDED_AT_ONCE:
        raise ExpeditionRefusal(
            words().refusals.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE)
        )


def _stand_by_hand(
    expedition: Expedition,
    actor: Any,
    beast: Beast,
    count: int,
    *,
    chain: list[str],
    picked: Sequence[RollRecord] = (),
) -> ExpeditionEvent:
    """Stand ``count`` of ``beast`` as an encounter added by hand, and log it.

    ``picked`` is the dice that chose the beast, kept in the event's payload
    before those that varied each monster's numbers.
    """
    encounter = Encounter.objects.create(
        expedition=expedition,
        entry_name=beast.name,
        count=count,
        chain=chain,
        stood_figures=True,
        day=expedition.days_in_wilderness,
        created_by=actor,
    )
    draws = RollerDraws(Roller(), purpose=VARIATION_PURPOSE)
    figures = _stand(expedition, encounter, beast, count, draws)
    return record_event(
        expedition,
        KIND_BEASTS_ADDED,
        actor=actor,
        payload={
            PAYLOAD_ENCOUNTER: encounter.pk,
            PAYLOAD_FIGURES: [figure.pk for figure in figures],
            PAYLOAD_ROLLS: roll_payload([*picked, *draws.records]),
        },
        lines=chain,
        within=_varied_said(draws),
        name=beast.name,
        count=count,
    )


def add_beasts(
    expedition_id: int, actor: Any, *, name: str, count: int
) -> ExpeditionEvent:
    """Stand beasts on the dashboard by hand, by the beast's name.

    A name is required: a blank one is refused, never read as "any beast".
    Only :func:`add_random_beasts` picks at random.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        name: A catalog beast's name or slug.
        count: How many, from 1 to :data:`MAX_ADDED_AT_ONCE`.

    Raises:
        ExpeditionRefusal: The count is out of range, the name is blank, or
            no beast has it.
    """
    _check_count(count)
    name = name.strip()
    if not name:
        raise ExpeditionRefusal(words().refusals.beast_name_required)
    with locked(expedition_id, actor) as expedition:
        return _stand_by_hand(expedition, actor, _beast_by_name(name), count, chain=[])


def add_random_beasts(
    expedition_id: int,
    actor: Any,
    *,
    count: int,
    category: str = "",
    difficulty: str = "",
) -> ExpeditionEvent:
    """Stand beasts picked at random among a kind and a difficulty.

    One beast is picked, and ``count`` of it stand: a pack is one kind of
    beast. The pick is the bestiary generator's own
    (:func:`bestiary.generation.pick_base`), drawn with the site's roller,
    and the die is kept in the event's payload.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        count: How many, from 1 to :data:`MAX_ADDED_AT_ONCE`.
        category: A key of the bestiary's kinds, or blank for any.
        difficulty: A key of the bestiary's difficulty bands, or blank for
            any.

    Returns:
        The log line; under it, what the beast was picked among.

    Raises:
        ExpeditionRefusal: The count is out of range, the kind or the
            difficulty is not one the bestiary has, or no beast is both.
    """
    _check_count(count)
    if (category and category not in CATEGORIES) or (
        difficulty and difficulty not in DIFFICULTY_BANDS
    ):
        raise ExpeditionRefusal(words().refusals.unknown_kind)
    with locked(expedition_id, actor) as expedition:
        draws = RollerDraws(Roller(), purpose=RANDOM_BEAST_PURPOSE)
        try:
            beast = pick_base(
                category=category or None, difficulty=difficulty or None, rng=draws
            )
        except Beast.DoesNotExist:
            raise ExpeditionRefusal(words().refusals.no_beast_matches) from None
        return _stand_by_hand(
            expedition,
            actor,
            beast,
            count,
            chain=[_random_pick_line(category, difficulty)],
            picked=draws.records,
        )


def random_picks_with_a_beast() -> list[tuple[str, str]]:
    """Each kind and difficulty "add at random" finds a beast among.

    Read with the filters :func:`bestiary.generation.pick_base` picks with
    (:func:`~bestiary.generation.catalog_queryset` and
    :func:`~bestiary.generation.in_band`), so the page switches Add off for
    just the pairs :func:`add_random_beasts` would refuse with
    ``refusals.no_beast_matches``. One query for each difficulty band and
    one for any.

    Returns:
        ``(category, difficulty)`` pairs, sorted, each blank for any.
    """
    catalog = catalog_queryset()
    picks: set[tuple[str, str]] = set()
    for difficulty in ("", *DIFFICULTY_BANDS):
        among = in_band(catalog, difficulty) if difficulty else catalog
        kinds = set(among.order_by().values_list("category", flat=True).distinct())
        if kinds:
            picks.add(("", difficulty))
        picks.update((kind, difficulty) for kind in kinds & CATEGORIES)
    return sorted(picks)


def _random_pick_line(category: str, difficulty: str) -> str:
    """What the log says a random pick was asked for."""
    said = words().encounters_panel
    labels = dict(CATEGORY_CHOICES)
    return words().log.random_pick.format(
        kind=labels[category] if category else said.any_kind,
        difficulty=difficulty or said.any_difficulty,
    )


def person_asked_for(written: str) -> PersonFoe:
    """Who "add a person" was asked for: what to call them and build them as.

    One of the archetypes the site builds, by its own name
    (:data:`battle.generation.ARCHETYPES`), or a calling
    :func:`gm.foe_people.person_foe` knows ("a scarred bandit", "guards"),
    which is how the AI-Game Master's fights and the canon's group tables
    name a person too.

    Raises:
        ExpeditionRefusal: Nothing was written, it is too long for a name,
            or it names no one the site can build.
    """
    asked = " ".join(written.split())
    refusals = words().refusals
    if not asked:
        raise ExpeditionRefusal(refusals.person_required)
    if len(asked) > FOE_NAME_MAX_LENGTH:
        raise ExpeditionRefusal(
            refusals.figure_name_too_long.format(maximum=FOE_NAME_MAX_LENGTH)
        )
    if asked.lower() in ARCHETYPES:
        return PersonFoe(label=_capitalised(asked.lower()), archetype=asked.lower())
    person = person_foe(asked)
    if person is None:
        raise ExpeditionRefusal(
            refusals.unknown_person.format(name=asked, archetypes=", ".join(ARCHETYPES))
        )
    return person


def add_people(
    expedition_id: int, actor: Any, *, calling: str, count: int
) -> ExpeditionEvent:
    """Stand people on the dashboard by hand: ``count`` of one calling.

    Each is a real generated character (:func:`_stand_person`), rolled with
    the site's roller, and every die is kept in the event's payload. They
    stand together as one encounter added by hand.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change, whose characters they become.
        calling: An archetype's name or a calling (:func:`person_asked_for`).
        count: How many, from 1 to :data:`MAX_ADDED_AT_ONCE`.

    Returns:
        The log line; under it, who each one is.

    Raises:
        ExpeditionRefusal: The count is out of range, or the calling names
            no one the site can build.
    """
    _check_count(count)
    person = person_asked_for(calling)
    with locked(expedition_id, actor) as expedition:
        rolls: list[RollRecord] = []
        roller = Roller(on_roll=rolls.append)
        encounter = Encounter.objects.create(
            expedition=expedition,
            entry_name=person.label,
            count=count,
            stood_figures=True,
            day=expedition.days_in_wilderness,
            created_by=actor,
        )
        people_names: set[str] = set()
        figures = [
            _stand_person(
                expedition,
                encounter,
                actor,
                roller,
                name=name,
                archetype=person.archetype,
                index=index,
                people_names=people_names,
            )
            for index, name in enumerate(
                _free_names(person.label, count, taken_names(expedition))
            )
        ]
        stood = words().log.person_stood
        lines = [
            stood.format(
                name=figure.display_name,
                person=figure.species,
                archetype=person.archetype,
            )
            for figure in figures
        ]
        encounter.chain = lines
        encounter.save(update_fields=["chain"])
        return record_event(
            expedition,
            KIND_PEOPLE_ADDED,
            actor=actor,
            payload={
                PAYLOAD_ENCOUNTER: encounter.pk,
                PAYLOAD_FIGURES: [figure.pk for figure in figures],
                PAYLOAD_ROLLS: roll_payload(rolls),
            },
            lines=lines,
            name=person.label,
            count=count,
        )


def clear_encounter(
    expedition_id: int, actor: Any, encounter_id: int
) -> ExpeditionEvent:
    """Clear an encounter from the dashboard when it is over.

    Its figures leave the page with it. The encounter and they stay in the
    database as a record, and the log keeps every line about them. Its
    people's generated characters go as a person removed's does: each that
    nobody has taken up is soft-deleted (:func:`expeditions.services
    .retire_generated`), and the event's payload says which. It keeps too
    what the figures had at the combat table and the fights that closed, so
    that Undo can bring the encounter back (:mod:`expeditions.kept`).

    Raises:
        Encounter.DoesNotExist: The expedition has no such encounter
            standing.
    """
    with locked(expedition_id, actor) as expedition:
        lock_everybody(expedition)
        encounter = expedition.encounters.get(pk=encounter_id, cleared_at__isnull=True)
        figures = list(encounter.figures.all())
        leaving = [figure_ref(figure.pk) for figure in figures]
        table = table_rows(
            expedition, expedition.seats.filter(figure__in=figures), leaving
        )
        # Its people's fights close while their characters are there to
        # take the line, and its figures' places at the table go with it.
        closed = leave_table(expedition, actor, leaving)
        encounter.cleared_at = timezone.now()
        encounter.save(update_fields=["cleared_at"])
        if not pairings_at_the_table(expedition).exists():
            # Nobody is set against anybody any more: the fight is over for
            # whoever is still in one.
            closed += close_fights(expedition, actor, open_fights(expedition))
        retired = retire_people(figures)
        return record_event(
            expedition,
            KIND_ENCOUNTER_CLEARED,
            actor=actor,
            payload={
                PAYLOAD_ENCOUNTER: encounter.pk,
                PAYLOAD_CLOSED: characters_of(closed),
                PAYLOAD_CHARACTERS_RETIRED: list(retired),
                KEPT: keep(table=table, closed=closed, retired=retired),
            },
            entry=encounter.entry_name,
        )


def standing_figure(expedition: Expedition, figure_id: int) -> ExpeditionFigure:
    """A figure standing on the expedition's dashboard.

    Raises:
        ExpeditionFigure.DoesNotExist: The expedition has no such figure, or
            its encounter was cleared.
    """
    return expedition.figures.select_related("beast").get(
        pk=figure_id, encounter__cleared_at__isnull=True
    )


def rename_figure(
    expedition_id: int, actor: Any, figure_id: int, name: str
) -> ExpeditionEvent | None:
    """Give a figure another name.

    The name it has already is taken as it stands, whatever it is: nothing
    changes and nothing is written (the answer is ``None``). A bestiary name
    may hold a character the rule below refuses (a typographic apostrophe),
    and pressing Rename without typing must not be refused for it.

    A name typed here is held to the rule the board holds a combatant's
    name to (``battle.views.COMBATANT_NAME_PATTERN``), in the board's own
    words, since a later slice seats these figures in a fight.

    Raises:
        ExpeditionFigure.DoesNotExist: No such figure stands here.
        ExpeditionRefusal: The name is empty, too long, uses a character a
            combatant's name may not, or is another standing figure's.
    """
    name = name.strip()
    refusals = words().refusals
    if not name:
        raise ExpeditionRefusal(refusals.figure_name_required)
    with locked(expedition_id, actor) as expedition:
        figure = standing_figure(expedition, figure_id)
        before = figure.display_name
        if name == before:
            return None
        if len(name) > FIGURE_NAME_MAX_LENGTH:
            raise ExpeditionRefusal(
                refusals.figure_name_too_long.format(maximum=FIGURE_NAME_MAX_LENGTH)
            )
        if not COMBATANT_NAME_PATTERN.match(name):
            raise ExpeditionRefusal(battle_refusal_words().views.name_characters)
        if name in taken_names(expedition):
            raise ExpeditionRefusal(refusals.figure_name_taken.format(name=name))
        figure.display_name = name
        figure.save(update_fields=["display_name"])
        return record_event(
            expedition,
            KIND_FIGURE_RENAMED,
            actor=actor,
            payload={
                PAYLOAD_FIGURE: figure.pk,
                PAYLOAD_BEFORE: before,
                PAYLOAD_AFTER: name,
                UNDO_KNOWS_IT: True,
            },
            before=before,
            after=name,
        )


def _damage_for(pool: str, maximum: int, current: int | None, damage: int) -> int:
    """The loss that leaves a pool at ``current``, or ``damage`` when it is
    left alone.

    Raises:
        ExpeditionRefusal: ``current`` is above the pool's maximum, or
            further below it than a record holds.
    """
    if current is None:
        return damage
    refusals = words().refusals
    if current > maximum:
        raise ExpeditionRefusal(
            refusals.pool_above_maximum.format(
                pool=pool, maximum=maximum, given=current
            )
        )
    if maximum - current > MAX_POOL_DAMAGE:
        raise ExpeditionRefusal(refusals.pool_too_far.format(pool=pool, given=current))
    return maximum - current


def set_figure_pools(
    expedition_id: int,
    actor: Any,
    figure_id: int,
    *,
    fatigue: int | None = None,
    body: int | None = None,
) -> ExpeditionEvent:
    """Set a monster's current Fatigue and/or Body.

    A monster's wounds are the dashboard's own to keep (a character's are
    the character's record's, through :func:`expeditions.services
    .set_member_pools`). The payload holds the damage columns before and
    after, for a later undo.

    Raises:
        ExpeditionFigure.DoesNotExist: No such figure stands here.
        ExpeditionRefusal: Neither pool was given, or one is above its
            maximum or further below it than a record holds.
    """
    if fatigue is None and body is None:
        raise ExpeditionRefusal(words().refusals.pools_nothing_given)
    said = words().party_panel
    with locked(expedition_id, actor) as expedition:
        figure = standing_figure(expedition, figure_id)
        if not figure.is_monster:
            return _set_person_pools(expedition, actor, figure, fatigue, body)
        before = {
            FATIGUE_DAMAGE: figure.fatigue_damage,
            BODY_DAMAGE: figure.body_damage,
        }
        saved = save_on_record(figure)
        figure.fatigue_damage = _damage_for(
            said.fatigue, figure.fatigue_maximum, fatigue, figure.fatigue_damage
        )
        figure.body_damage = _damage_for(
            said.body, figure.body_maximum, body, figure.body_damage
        )
        figure.save(update_fields=[FATIGUE_DAMAGE, BODY_DAMAGE])
        return record_event(
            expedition,
            KIND_FIGURE_POOLS,
            actor=actor,
            payload={
                PAYLOAD_FIGURE: figure.pk,
                # On no character's record.
                PAYLOAD_CHARACTER: None,
                PAYLOAD_BEFORE: before,
                PAYLOAD_AFTER: {
                    FATIGUE_DAMAGE: figure.fatigue_damage,
                    BODY_DAMAGE: figure.body_damage,
                },
                **last_save_change(saved, figure),
            },
            name=figure.display_name,
            fatigue=figure.current_fatigue,
            fatigue_maximum=figure.fatigue_maximum,
            body=figure.current_body,
            body_maximum=figure.body_maximum,
        )


def _set_person_pools(
    expedition: Expedition,
    actor: Any,
    figure: ExpeditionFigure,
    fatigue: int | None,
    body: int | None,
) -> ExpeditionEvent:
    """Set a person's pools on their own record, as a party member's are set.

    Through :func:`characters.services.set_current_pools`, so the character's
    history gets its line and its sheet shows the same figures.

    Raises:
        ExpeditionFigure.DoesNotExist: The person's character is gone.
        Character.DoesNotExist: It was deleted.
        CharacterChangeError: The character service's own refusal.
    """
    if figure.character_id is None:
        raise ExpeditionFigure.DoesNotExist(figure.display_name)
    before: dict[str, int] = {}
    saved: dict[str, str | None] = {}

    def read_before(locked_character: Character) -> None:
        before.update(damage_columns(locked_character))
        saved.update(save_on_record(locked_character))

    result = character_services.set_current_pools(
        figure.character_id,
        fatigue=fatigue,
        body=body,
        actor=actor,
        authorize=read_before,
        is_game_master=actor.can_manage_users,
    )
    condition = result.character.condition
    assert condition is not None, "a generated character's pools are known"
    return record_event(
        expedition,
        KIND_FIGURE_POOLS,
        actor=actor,
        payload={
            PAYLOAD_FIGURE: figure.pk,
            # Whose record holds the pools: what Undo writes to.
            PAYLOAD_CHARACTER: figure.character_id,
            PAYLOAD_BEFORE: before,
            PAYLOAD_AFTER: damage_columns(result.character),
            **last_save_change(saved, result.character),
        },
        name=figure.display_name,
        fatigue=condition.fatigue,
        fatigue_maximum=condition.fatigue_maximum,
        body=condition.body,
        body_maximum=condition.body_maximum,
    )


def stat_labels() -> dict[str, str]:
    """What the log and a card call each number of a stat block."""
    party = words().party_panel
    monsters = words().monsters_panel
    return {
        **dict(CORE_ATTRIBUTE_FIELDS),
        FATIGUE_POOL: party.fatigue,
        BODY_POOL: party.body,
        ARMOUR_TIER: monsters.armour,
        STOPS: monsters.stops,
        MOVEMENT: monsters.movement,
        SIZE_HEXES: monsters.size,
    }


def remove_figure(expedition_id: int, actor: Any, figure_id: int) -> ExpeditionEvent:
    """Take one figure off the dashboard. The line keeps the figure, its
    place at the combat table and what closed with it, for Undo to put back
    (:mod:`expeditions.kept`).

    Raises:
        ExpeditionFigure.DoesNotExist: No such figure stands here.
    """
    with locked(expedition_id, actor) as expedition:
        figure = standing_figure(expedition, figure_id)
        removed, name = figure.pk, figure.display_name
        character_id = figure.character_id
        figures = figure_rows(figure)
        leaving = [figure_ref(figure.pk)]
        table = table_rows(expedition, expedition.seats.filter(figure=figure), leaving)
        # A person's fight closes before their character can be retired.
        closed = leave_table(expedition, actor, leaving)
        figure.delete()
        payload: dict[str, Any] = {
            PAYLOAD_FIGURE: removed,
            PAYLOAD_ENCOUNTER: figure.encounter_id,
            PAYLOAD_CLOSED: characters_of(closed),
        }
        retired: dict[int, datetime] = {}
        if character_id is not None:
            deleted_at = retire_generated(character_id)
            payload[PAYLOAD_CHARACTER_RETIRED] = deleted_at is not None
            if deleted_at is not None:
                retired[character_id] = deleted_at
        payload[KEPT] = keep(
            figures=figures, table=table, closed=closed, retired=retired
        )
        return record_event(
            expedition,
            KIND_FIGURE_REMOVED,
            actor=actor,
            payload=payload,
            name=name,
        )


@dataclass(frozen=True)
class PersonReading:
    """A person's figure, read from their character's own record.

    Attributes:
        character: The generated character, or ``None`` when it is gone.
        shown: Whether more than the name is drawn: false for a character
            that was deleted, here or on its own sheet.
        condition: Where the injury table puts them now.
        weapon_in_hand: The name of the weapon in hand, or ``""`` for none.
        carries_no_weapon: Whether the character has no weapon at all
            (``Character.carries_no_weapon``); false when not shown.
    """

    character: Character | None
    shown: bool
    condition: CurrentCondition | None
    weapon_in_hand: str
    carries_no_weapon: bool


@dataclass(frozen=True)
class NumberBox:
    """One whole number of a monster's stat block, as the Refine form's box
    for it.

    Attributes:
        name: Its key in the stat block, and the box's name.
        label: What the form calls it.
        value: What the stat block holds.
        least: The least it may be.
    """

    name: str
    label: str
    value: int
    least: int


def number_boxes(stats: dict[str, Any]) -> list[NumberBox]:
    """The Refine form's number boxes for a stat block, in the card's order.

    The two pools are named as what they are unhurt, since the card beside
    them shows what is left.
    """
    monsters = words().monsters_panel
    labels = {
        **stat_labels(),
        FATIGUE_POOL: monsters.fatigue_pool_label,
        BODY_POOL: monsters.body_pool_label,
    }
    return [
        NumberBox(name=name, label=labels[name], value=stats[name], least=least)
        for name, least in NUMBER_LEASTS.items()
    ]


@dataclass(frozen=True)
class FigureCard:
    """One figure as its card shows it.

    Attributes:
        figure: The figure.
        attributes: A monster's six attributes, named as the sheet
            abbreviates them; none for a person.
        person: For a person, their character's reading; ``None`` for a
            monster.
        numbers: A monster's whole numbers, as the Refine form's boxes; none
            for a person.
        block_mark: The mark of a monster's stat block as drawn, which its
            Refine form sends back (:func:`expeditions.figures.block_mark`);
            ``""`` for a person.
        ref: How the page names the figure as a fighter
            (:func:`expeditions.seating.figure_ref`).
        fall: How it has fallen, if it has: unconscious or dead
            (:func:`expeditions.seating.fall_of`); ``None`` for a living person
            who cannot be seated.
        battles: The live battles on the hex board that hold a person, the
            oldest first (:func:`expeditions.services.live_fights`); empty
            for none.
    """

    figure: ExpeditionFigure
    attributes: list[AttributeReading]
    person: PersonReading | None = None
    numbers: tuple[NumberBox, ...] = ()
    block_mark: str = ""
    ref: str = ""
    fall: Fall | None = None
    battles: tuple[Battle, ...] = ()


def _person_reading(figure: ExpeditionFigure) -> PersonReading:
    character = figure.character
    shown = character is not None and not character.is_deleted
    return PersonReading(
        character=character,
        shown=shown,
        condition=character.condition if character is not None and shown else None,
        weapon_in_hand=(
            weapon_in_hand_name(character) if character is not None and shown else ""
        ),
        carries_no_weapon=(
            character is not None and shown and character.carries_no_weapon
        ),
    )


def _fall(figure: ExpeditionFigure) -> Fall | None:
    """How a figure has fallen, as the engine would seat it now.

    A person whose character is unfinished or deleted cannot be seated, so the
    engine says nothing of them; a death their record holds is still said, and
    ``None`` is every other such person.
    """
    try:
        return fall_of(seated(Seat(figure=figure), 1))
    except NotSeated:
        character = figure.character
        if character is None or character.is_alive:
            return None
        return fall_of_the_dead()


def _card(
    figure: ExpeditionFigure, fights: Mapping[int, tuple[Battle, ...]]
) -> FigureCard:
    ref, fall = figure_ref(figure.pk), _fall(figure)
    if not figure.is_monster:
        return FigureCard(
            figure=figure,
            attributes=[],
            person=_person_reading(figure),
            ref=ref,
            fall=fall,
            battles=(
                ()
                if figure.character_id is None
                else fights.get(figure.character_id, ())
            ),
        )
    return FigureCard(
        figure=figure,
        ref=ref,
        fall=fall,
        attributes=attribute_readings(figure.stats),
        numbers=tuple(number_boxes(figure.stats)),
        block_mark=block_mark(figure.stats),
    )


@dataclass(frozen=True)
class EncounterGroup:
    """One standing encounter and the figures in it, as the panel shows them."""

    encounter: Encounter
    cards: list[FigureCard]

    @property
    def listed(self) -> int | None:
        """How many its heading counts: who is on the list now, the dead
        among them (#591). For a row that stands no figure, which has no
        list, how many appeared, or ``None`` when its row has no dice."""
        if self.encounter.stood_figures:
            return len(self.cards)
        return self.encounter.count

    @property
    def dead(self) -> int:
        """How many of those on the list are dead, as their cards say."""
        return sum(card.fall is not None and card.fall.is_dead for card in self.cards)

    @property
    def has_people(self) -> bool:
        """Whether a person stands in it, whose character clearing it may
        delete: the question asked before it is cleared says so."""
        return any(card.person is not None for card in self.cards)


def encounter_groups(
    expedition: Expedition, fights: Mapping[int, tuple[Battle, ...]] | None = None
) -> list[EncounterGroup]:
    """The encounters standing on the dashboard, newest first, with their figures.

    Reads only: nothing is locked and nothing is written.

    Args:
        expedition: The expedition.
        fights: The live battles holding those at the table, when the caller
            has read them already (:func:`expeditions.services.live_fights`).
    """
    fights = live_fights(expedition) if fights is None else fights
    standing = expedition.encounters.filter(cleared_at__isnull=True).prefetch_related(
        Prefetch(
            "figures",
            queryset=ExpeditionFigure.objects.select_related("character__user"),
        )
    )
    return [
        EncounterGroup(
            encounter=encounter,
            cards=[_card(figure, fights) for figure in encounter.figures.all()],
        )
        for encounter in standing
    ]
