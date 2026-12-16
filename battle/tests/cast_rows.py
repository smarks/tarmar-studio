"""The cast stage's rows, one to a spell and target, read back out of the
payload that holds them a spell at a time (``casts``, #365)."""


def cast_rows(magic: dict, *, true_cast: bool = False) -> list[dict]:
    """The payload's rows for the recipe casts, or for the True casts.

    Args:
        magic: What ``caster_magic`` returns, for either profile.
        true_cast: Whether to read the True casts in the recipe casts' place.

    Returns:
        Each target of each spell with the spell's ``key``, ``name`` and
        ``true_cast`` beside its own words, in the stage's order.
    """
    return [
        {
            "key": cast["key"],
            "name": cast["name"],
            "true_cast": cast["true_cast"],
            **target,
        }
        for cast in magic["casts"]
        if cast["true_cast"] is true_cast
        for target in cast["targets"]
    ]
