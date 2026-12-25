"""GM beast generation: catalog picks and bounded stat variants.

A generated beast is a saved ``Beast`` row flagged ``is_generated=True`` whose
``base_beast`` points at the catalog entry it was varied from. Stats vary
within ± :data:`VARIATION` of the base (each stat independently), pools are
re-derived from the varied stats through the same translation formulas, and
the derived armour tier is re-read from the varied stops.
"""

import random

from django.db.models import Q

from characters.constants import CHARACTER_ATTRIBUTE_FIELDS
from common.conflicts import insert_with_free_value
from common.rolling import Draws

from .models import Beast
from .translation import derive_pools, tier_for_stops

# Bound on per-stat variation for generated variants.
VARIATION = 0.15

# Difficulty bands by base-beast strength: a quick GM-facing knob that maps
# onto the catalog's natural ST spread.
DIFFICULTY_BANDS: dict[str, tuple[int, int | None]] = {
    "easy": (1, 9),
    "moderate": (10, 24),
    "hard": (25, 59),
    "deadly": (60, None),
}

# A beast carries the same six attributes a character does.
_VARIED_STATS = (
    *CHARACTER_ATTRIBUTE_FIELDS,
    "movement",
    "stops",
)


def _varied(value: int, rng: Draws) -> int:
    """``value`` shifted by a uniform ±VARIATION factor, floored at its band.

    Never drops a positive stat to zero, and never moves a zero (a rooted
    plant's movement stays 0).
    """
    if value == 0:
        return 0
    low = round(value * (1 - VARIATION))
    high = round(value * (1 + VARIATION))
    return max(1, rng.randint(min(low, high), max(low, high)))


def catalog_queryset():
    """The browsable catalog: fixture beasts only, never generated variants."""
    return Beast.objects.filter(is_generated=False)


def in_band(queryset, difficulty: str):
    """``queryset``'s beasts whose strength falls in the ``difficulty`` band.

    Args:
        queryset: Beasts.
        difficulty: A key of :data:`DIFFICULTY_BANDS`.

    Raises:
        ValueError: if ``difficulty`` is not a known band.
    """
    if difficulty not in DIFFICULTY_BANDS:
        raise ValueError(f"Unknown difficulty band: {difficulty}")
    minimum, maximum = DIFFICULTY_BANDS[difficulty]
    queryset = queryset.filter(strength__gte=minimum)
    if maximum is not None:
        queryset = queryset.filter(strength__lte=maximum)
    return queryset


def band_for_strength(strength: int) -> str:
    """The difficulty band a beast of ``strength`` falls in.

    The bands are read off the catalog's strength (:data:`DIFFICULTY_BANDS`),
    so the band a character's strength falls in holds the beasts of about
    its strength (tarmar-studio #202). A strength below the weakest band is
    in it.

    Args:
        strength: A strength score.

    Returns:
        A key of :data:`DIFFICULTY_BANDS`.
    """
    for band, (_minimum, maximum) in DIFFICULTY_BANDS.items():
        if maximum is None or strength <= maximum:
            return band
    raise AssertionError("the last band is open-ended")  # pragma: no cover


def pick_base(
    *,
    name: str | None = None,
    category: str | None = None,
    difficulty: str | None = None,
    rng: Draws | None = None,
) -> Beast:
    """Choose the catalog beast to vary: exact name, or random within filters.

    Raises:
        Beast.DoesNotExist: if no catalog beast matches the request.
        ValueError: if ``difficulty`` is not a known band.
    """
    rng = rng or random.Random()
    queryset = catalog_queryset()
    if name:
        return queryset.get(Q(name__iexact=name) | Q(slug=name))
    if category:
        queryset = queryset.filter(category=category)
    if difficulty:
        queryset = in_band(queryset, difficulty)
    identifiers = list(queryset.values_list("pk", flat=True))
    if not identifiers:
        raise Beast.DoesNotExist("No catalog beast matches the request")
    return queryset.get(pk=rng.choice(identifiers))


def _unique_slug(base_slug: str) -> str:
    """The first ``{base_slug}-variant-{n}`` no beast holds *right now*.

    A read: another request may take the slug before the caller inserts it,
    so :func:`generate_variant` retries on the unique conflict.
    """
    suffix = 1
    while True:
        candidate = f"{base_slug}-variant-{suffix}"
        if not Beast.objects.filter(slug=candidate).exists():
            return candidate
        suffix += 1


def varied_fields(base: Beast, rng: Draws) -> dict[str, int | str]:
    """The numbers of one ±15% variation of ``base``, saving nothing.

    The arithmetic of a variant in one place: each varied stat drawn
    independently, the pools derived again from the varied attributes, and
    the armour tier read again from the varied stops. A saved variant
    (:func:`generate_variant`) and a monster varied on the adventure
    dashboard (tarmar-studio #427), which keeps its numbers on a row of its
    own and saves no ``Beast``, are both built from this.

    Args:
        base: The beast to vary; the catalog's own, so a variation never
            compounds another.
        rng: What the variation is drawn from: a ``random.Random``, whose
            sequence this keeps draw for draw, or the site's dice
            (:class:`common.rolling.RollerDraws`).

    Returns:
        The varied stats by ``Beast`` field name, with ``fatigue_pool``,
        ``body_pool`` and ``armour_tier`` to match them.
    """
    varied: dict[str, int] = {
        stat: _varied(getattr(base, stat), rng) for stat in _VARIED_STATS
    }
    fatigue_pool, body_pool = derive_pools(varied)
    return {
        **varied,
        "fatigue_pool": fatigue_pool,
        "body_pool": body_pool,
        "armour_tier": tier_for_stops(varied["stops"]),
    }


def generate_variant(base: Beast, rng: Draws | None = None) -> Beast:
    """Save and return a ±15% variant of ``base``, flagged as generated.

    The slug column is unique and :func:`_unique_slug` only reads, so two
    variants of one beast generated at the same moment can pick the same
    free slug (tarmar-studio #480). The loser's insert, made in a savepoint
    so an enclosing transaction survives it, finds the slug taken and picks
    again (:func:`common.conflicts.insert_with_free_value`); each refusal means
    another beast took a slug, and the tries are bounded.

    Raises:
        IntegrityError: Every try found its slug taken.
    """
    rng = rng or random.Random()
    variant_number = base.variants.count() + 1
    fields = varied_fields(base, rng)

    def insert(slug: str) -> Beast:
        return Beast.objects.create(
            name=f"{base.name} (variant {variant_number})",
            slug=slug,
            category=base.category,
            description=base.description,
            attacks=base.attacks,
            special_abilities=base.special_abilities,
            size_hexes=base.size_hexes,
            source_page=base.source_page,
            is_generated=True,
            base_beast=base,
            **fields,
        )

    return insert_with_free_value(lambda: _unique_slug(base.slug), insert)
