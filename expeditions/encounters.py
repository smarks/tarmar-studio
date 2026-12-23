"""Encounters and monsters on the adventure dashboard (issue #427).

Nothing here is made up. An encounter is rolled on the site's own wilderness
tables (:func:`encounters.generation.generate_encounter`) with the site's
roller, a monster is a copy of a bestiary beast's numbers
(:func:`expeditions.figures.stats_of`), and a variation and a random pick are
the bestiary generator's own (:func:`bestiary.generation.varied_fields`,
:func:`~bestiary.generation.pick_base`), drawn with the same roller
(:class:`common.rolling.RollerDraws`). Every roll and every change is written
to the expedition's log as it happens, and every die is kept in its event.

As in :mod:`expeditions.services`, every function that changes anything takes
the acting account and refuses one that is not a Game Master or an admin, and
holds the expedition's row locked while it works.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from django.db.models import Prefetch
from django.utils import timezone

from battle.generation import generate_character
from battle.refusal_words import refusal_words as battle_refusal_words
from battle.services import numbered_name
from battle.views import COMBATANT_NAME_PATTERN
from bestiary.generation import (
    DIFFICULTY_BANDS,
    catalog_queryset,
    pick_base,
    varied_fields,
)
from bestiary.models import CATEGORY_CHOICES, Beast
from characters import services as character_services
from characters.constants import CORE_ATTRIBUTE_FIELDS
from characters.models import Character, CurrentCondition
from characters.services import MAX_POOL_DAMAGE
from common.rolling import Roller, RollerDraws, roll_payload
from encounters.generation import TERRAINS, GeneratedEncounter, generate_encounter

from .events import record_event
from .figures import (
    ARMOUR_TIER,
    BODY_POOL,
    FATIGUE_POOL,
    MOVEMENT,
    STOPS,
    AttributeReading,
    attribute_readings,
    stats_of,
    validate_stats,
)
from .groups import GroupComposition, compose_group
from .models import (
    FIGURE_NAME_MAX_LENGTH,
    KIND_BEASTS_ADDED,
    KIND_ENCOUNTER_CLEARED,
    KIND_ENCOUNTER_ROLLED,
    KIND_FIGURE_POOLS,
    KIND_FIGURE_REMOVED,
    KIND_FIGURE_RENAMED,
    KIND_FIGURE_VARIED,
    Encounter,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
)
from .services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    ExpeditionRefusal,
    damage_columns,
    locked,
    weapon_in_hand_name,
)
from .wording import words

#: The most figures one "add by hand" stands on the dashboard at once.
MAX_ADDED_AT_ONCE = 30

#: The kinds of beast a random pick may be asked for, by the bestiary's key.
CATEGORIES: frozenset[str] = frozenset(key for key, _label in CATEGORY_CHOICES)

#: What an event's payload holds, beside the before and after of a change.
PAYLOAD_ENCOUNTER = "encounter_id"
PAYLOAD_FIGURE = "figure_id"
PAYLOAD_FIGURES = "figure_ids"
PAYLOAD_ROLLS = "rolls"
#: Whether removing a person's figure deleted their generated character too.
PAYLOAD_CHARACTER_RETIRED = "character_deleted"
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
            dice=record.specification,
            roll=record.total,
            entry=step.entry_name,
        )
        for step, record in zip(rolled.steps, rolled.rolls, strict=False)
    ]
    for record in rolled.rolls[len(rolled.steps) :]:
        lines.append(
            said.count_roll.format(
                dice=record.specification,
                faces=", ".join(str(face) for face in record.faces),
                total=record.total,
            )
        )
    return lines


def _taken_names(expedition: Expedition) -> set[str]:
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


def _stand(
    expedition: Expedition, encounter: Encounter, beast: Beast, count: int
) -> list[ExpeditionFigure]:
    """Stand ``count`` figures of ``beast`` in ``encounter``, each with its
    own copy of the beast's numbers."""
    stats = stats_of(beast)
    validate_stats(stats)
    names = _free_names(beast.name, count, _taken_names(expedition))
    return ExpeditionFigure.objects.bulk_create(
        ExpeditionFigure(
            expedition=expedition,
            encounter=encounter,
            beast=beast,
            species=beast.name,
            display_name=name,
            stats=stats_of(beast),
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
            dice=strength_roll.specification,
            roll=strength_roll.total,
            strength=composition.strength,
            leader=leader.role,
        )
    ]
    lines += [
        said.group_member.format(
            dice=record.specification, roll=record.total, role=member.role
        )
        for record, member in zip(member_rolls, others, strict=True)
    ]
    return lines


def _stand_group(
    expedition: Expedition,
    encounter: Encounter,
    composition: GroupComposition,
    actor: Any,
    roller: Roller,
) -> list[ExpeditionFigure]:
    """Stand each head of a band the group tables made.

    A head that fights as a bestiary beast is a monster, as any other is. A
    head that fights as a person is a real generated character
    (:func:`battle.generation.generate_character`, as the board's and the
    AI-Game Master's people are): rolled with ``roller``, given the
    archetype's gear from the catalog, unplayed, private, and the Game
    Master's who rolled the encounter. Each is named by its role, numbered
    as figures are.
    """
    taken = _taken_names(expedition)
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
                stats=stats_of(beast),
            )
        else:
            assert pointer.archetype is not None
            # The same-archetype index varies the weapon skill, as it does
            # for the board's generated fighters.
            index = of_each_archetype.get(pointer.archetype, 0)
            of_each_archetype[pointer.archetype] = index + 1
            person = generate_character(
                actor,
                expedition.name,
                index,
                archetypes=(pointer.archetype,),
                rng=random.Random(),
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
    The terrain becomes the expedition's, so the next roll starts there.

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
        # One roller for the whole encounter: the tables, then the band's
        # make-up, then its people's own dice.
        roller = Roller()
        rolled = generate_encounter(terrain, roller=roller)
        entry = rolled.entry
        chain = chain_lines(rolled)
        rolls = list(rolled.rolls)
        composition = None
        if entry.beast_slug is None:
            composition = compose_group(entry.name, rolled.count or 1, roller)
        if composition is not None:
            chain += group_lines(composition)
            rolls += composition.rolls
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
        if entry.beast_slug is not None:
            beast = _catalog_beast(entry.name, entry.beast_slug)
            figures = _stand(expedition, encounter, beast, rolled.count or 1)
        elif composition is not None:
            figures = _stand_group(expedition, encounter, composition, actor, roller)
        expedition.terrain = terrain
        expedition.save(update_fields=["terrain", "updated_at"])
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
            terrain=terrain,
            entry=entry.name,
            count=rolled.count_label,
        )


#: What each draw through the site's roller is for, as its record says.
RANDOM_BEAST_PURPOSE = "random beast"
VARIATION_PURPOSE = "variation"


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
        ExpeditionRefusal: Below 1 or above :data:`MAX_ADDED_AT_ONCE`.
    """
    if not 1 <= count <= MAX_ADDED_AT_ONCE:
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
    draws: RollerDraws | None = None,
) -> ExpeditionEvent:
    """Stand ``count`` of ``beast`` as an encounter added by hand, and log it."""
    encounter = Encounter.objects.create(
        expedition=expedition,
        entry_name=beast.name,
        count=count,
        chain=chain,
        stood_figures=True,
        day=expedition.days_in_wilderness,
        created_by=actor,
    )
    figures = _stand(expedition, encounter, beast, count)
    payload: dict[str, Any] = {
        PAYLOAD_ENCOUNTER: encounter.pk,
        PAYLOAD_FIGURES: [figure.pk for figure in figures],
    }
    if draws is not None:
        payload[PAYLOAD_ROLLS] = roll_payload(draws.records)
    return record_event(
        expedition,
        KIND_BEASTS_ADDED,
        actor=actor,
        payload=payload,
        lines=chain,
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
            draws=draws,
        )


def _random_pick_line(category: str, difficulty: str) -> str:
    """What the log says a random pick was asked for."""
    said = words().encounters_panel
    labels = dict(CATEGORY_CHOICES)
    return words().log.random_pick.format(
        kind=labels[category] if category else said.any_kind,
        difficulty=difficulty or said.any_difficulty,
    )


def clear_encounter(
    expedition_id: int, actor: Any, encounter_id: int
) -> ExpeditionEvent:
    """Clear an encounter from the dashboard when it is over.

    Its figures leave the page with it. The encounter and they stay in the
    database as a record, and the log keeps every line about them.

    Raises:
        Encounter.DoesNotExist: The expedition has no such encounter
            standing.
    """
    with locked(expedition_id, actor) as expedition:
        encounter = expedition.encounters.get(pk=encounter_id, cleared_at__isnull=True)
        encounter.cleared_at = timezone.now()
        encounter.save(update_fields=["cleared_at"])
        return record_event(
            expedition,
            KIND_ENCOUNTER_CLEARED,
            actor=actor,
            payload={PAYLOAD_ENCOUNTER: encounter.pk},
            entry=encounter.entry_name,
        )


def _standing_figure(expedition: Expedition, figure_id: int) -> ExpeditionFigure:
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
        figure = _standing_figure(expedition, figure_id)
        before = figure.display_name
        if name == before:
            return None
        if len(name) > FIGURE_NAME_MAX_LENGTH:
            raise ExpeditionRefusal(
                refusals.figure_name_too_long.format(maximum=FIGURE_NAME_MAX_LENGTH)
            )
        if not COMBATANT_NAME_PATTERN.match(name):
            raise ExpeditionRefusal(battle_refusal_words().views.name_characters)
        if name in _taken_names(expedition):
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
        figure = _standing_figure(expedition, figure_id)
        if not figure.is_monster:
            return _set_person_pools(expedition, actor, figure, fatigue, body)
        before = {
            FATIGUE_DAMAGE: figure.fatigue_damage,
            BODY_DAMAGE: figure.body_damage,
        }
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
                PAYLOAD_BEFORE: before,
                PAYLOAD_AFTER: {
                    FATIGUE_DAMAGE: figure.fatigue_damage,
                    BODY_DAMAGE: figure.body_damage,
                },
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

    def read_before(locked_character: Character) -> None:
        before.update(damage_columns(locked_character))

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
            PAYLOAD_BEFORE: before,
            PAYLOAD_AFTER: damage_columns(result.character),
        },
        name=figure.display_name,
        fatigue=condition.fatigue,
        fatigue_maximum=condition.fatigue_maximum,
        body=condition.body,
        body_maximum=condition.body_maximum,
    )


def _stat_labels() -> dict[str, str]:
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
    }


def vary_figure(expedition_id: int, actor: Any, figure_id: int) -> ExpeditionEvent:
    """Vary a figure's numbers within the bestiary's bounds.

    Always from the catalog beast the figure was generated from, never from
    the numbers it has now, so varying twice does not walk away from the
    catalog. Its attacks, its special abilities and what it has lost stay as
    they are. The arithmetic is the bestiary generator's own, drawn with the
    site's roller: one die for each number that has more than one value it
    could come to, each kept in the event's payload.

    Returns:
        The log line; under it, each number that changed.

    Raises:
        ExpeditionFigure.DoesNotExist: No such figure stands here.
        ExpeditionRefusal: The figure's beast is no longer in the bestiary.
    """
    with locked(expedition_id, actor) as expedition:
        figure = _standing_figure(expedition, figure_id)
        if not figure.is_monster:
            raise ExpeditionRefusal(
                words().refusals.vary_person.format(name=figure.display_name)
            )
        if figure.beast is None:
            raise ExpeditionRefusal(
                words().refusals.vary_no_base.format(name=figure.display_name)
            )
        before = dict(figure.stats)
        draws = RollerDraws(Roller(), purpose=VARIATION_PURPOSE)
        after = {**before, **varied_fields(figure.beast, draws)}
        figure.stats = after
        figure.save(update_fields=["stats"])
        change = words().log.stat_change
        lines = [
            change.format(stat=label, before=before[name], after=after[name])
            for name, label in _stat_labels().items()
            if before[name] != after[name]
        ]
        return record_event(
            expedition,
            KIND_FIGURE_VARIED,
            actor=actor,
            payload={
                PAYLOAD_FIGURE: figure.pk,
                PAYLOAD_BEFORE: before,
                PAYLOAD_AFTER: after,
                PAYLOAD_ROLLS: roll_payload(draws.records),
            },
            lines=lines,
            name=figure.display_name,
            species=figure.species,
        )


def remove_figure(expedition_id: int, actor: Any, figure_id: int) -> ExpeditionEvent:
    """Take one figure off the dashboard for good.

    Raises:
        ExpeditionFigure.DoesNotExist: No such figure stands here.
    """
    with locked(expedition_id, actor) as expedition:
        figure = _standing_figure(expedition, figure_id)
        removed, name = figure.pk, figure.display_name
        character_id = figure.character_id
        figure.delete()
        payload: dict[str, Any] = {PAYLOAD_FIGURE: removed}
        if character_id is not None:
            payload[PAYLOAD_CHARACTER_RETIRED] = _retire_generated(character_id)
        return record_event(
            expedition,
            KIND_FIGURE_REMOVED,
            actor=actor,
            payload=payload,
            name=name,
        )


def _retire_generated(character_id: int) -> bool:
    """Soft-delete a person's generated character once their figure is gone.

    Only while it is still what the encounter made: never played, in no
    party, seated in no battle, and standing on no other dashboard.
    Otherwise somebody has taken it up, and it is left alone. A soft delete,
    as the sheet's own Delete is: it can be restored.

    Returns:
        Whether the character was deleted.
    """
    character = (
        Character.objects.select_for_update()
        .filter(pk=character_id, is_deleted=False)
        .first()
    )
    if (
        character is None
        or character.is_played
        or character.party_memberships.exists()
        or character.battle_combatants.exists()
        or ExpeditionFigure.objects.filter(character=character).exists()
    ):
        return False
    character.is_deleted = True
    character.deleted_at = timezone.now()
    character.save(update_fields=["is_deleted", "deleted_at"])
    return True


@dataclass(frozen=True)
class PersonReading:
    """A person's figure, read from their character's own record.

    Attributes:
        character: The generated character, or ``None`` when it is gone.
        shown: Whether more than the name is drawn: false for a character
            that was deleted, here or on its own sheet.
        condition: Where the injury table puts them now.
        weapon_in_hand: The name of the weapon in hand, or ``""`` for none.
    """

    character: Character | None
    shown: bool
    condition: CurrentCondition | None
    weapon_in_hand: str


@dataclass(frozen=True)
class FigureCard:
    """One figure as its card shows it.

    Attributes:
        figure: The figure.
        attributes: A monster's six attributes, named as the sheet
            abbreviates them; none for a person.
        can_vary: Whether it is a monster the catalog still has the beast
            to vary from.
        person: For a person, their character's reading; ``None`` for a
            monster.
    """

    figure: ExpeditionFigure
    attributes: list[AttributeReading]
    can_vary: bool
    person: PersonReading | None = None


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
    )


def _card(figure: ExpeditionFigure) -> FigureCard:
    if not figure.is_monster:
        return FigureCard(
            figure=figure, attributes=[], can_vary=False, person=_person_reading(figure)
        )
    return FigureCard(
        figure=figure,
        attributes=attribute_readings(figure.stats),
        can_vary=figure.beast_id is not None,
    )


@dataclass(frozen=True)
class EncounterGroup:
    """One standing encounter and the figures in it, as the panel shows them."""

    encounter: Encounter
    cards: list[FigureCard]


def encounter_groups(expedition: Expedition) -> list[EncounterGroup]:
    """The encounters standing on the dashboard, newest first, with their figures.

    Reads only: nothing is locked and nothing is written.
    """
    standing = expedition.encounters.filter(cleared_at__isnull=True).prefetch_related(
        Prefetch(
            "figures",
            queryset=ExpeditionFigure.objects.select_related("character__user"),
        )
    )
    return [
        EncounterGroup(
            encounter=encounter,
            cards=[_card(figure) for figure in encounter.figures.all()],
        )
        for encounter in standing
    ]
