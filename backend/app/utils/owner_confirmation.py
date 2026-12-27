"""When a capture counts as owner confirmed: a person named a species for it.

``manual_tagged`` is set by an owner's species pick or confirmation and by an owner-confirmed
upload. Asking for another score sets nothing: the model names the bird, and an earlier
confirmation ends if it names a different one. Tagging a capture as Unknown Bird, or as any
label the Explorer shows as Unknown Bird, confirms nothing. The visit badge, the capture badge
and the Explorer's Owner confirmed filter all read this one rule.
"""

from typing import NamedTuple

import aiosqlite

from app.utils.canonical_species import UNKNOWN_BIRD_DISPLAY_LABEL, user_facing_species_label

OWNER_NAMED_SPECIES_SQL_FUNCTION = "yawamf_owner_named_species"


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def owner_named_species(display_name: object, category_name: object) -> int:
    """1 when the presenter would show a species name rather than Unknown Bird, else 0.

    This is the function SQL calls, so a query and the presenter cannot disagree about
    whitespace, case or a configured unknown label.
    """
    shown = user_facing_species_label(_text(display_name), raw_label=_text(category_name))
    return int(shown != UNKNOWN_BIRD_DISPLAY_LABEL)


def is_owner_confirmed(manual_tagged: object, display_name: str | None, category_name: str | None) -> bool:
    """An owner named a species: the capture would not be shown as Unknown Bird."""
    return bool(manual_tagged) and owner_named_species(display_name, category_name) == 1


class BirdIdentity(NamedTuple):
    """The names and ids a visit's identification carries, any of which may be missing."""

    species_id: int | None = None
    taxa_id: int | None = None
    scientific_name: str | None = None
    category_name: str | None = None
    common_name: str | None = None


def _name_key(value: str | None) -> str:
    return " ".join((value or "").split()).casefold()


def is_same_bird(confirmed: BirdIdentity, named: BirdIdentity) -> bool:
    """Whether a model names the bird the owner confirmed, however either of them spells it.

    Scientific names and ids decide when both sides have them, because two species can share a
    common name. Any shared name counts only while one side is still without those.
    """
    scientific = _name_key(confirmed.scientific_name), _name_key(named.scientific_name)
    if all(scientific) and scientific[0] == scientific[1]:
        return True
    for ids in ((confirmed.species_id, named.species_id), (confirmed.taxa_id, named.taxa_id)):
        if None not in ids:
            return ids[0] == ids[1]
    if all(scientific):
        return False

    def names(bird: BirdIdentity) -> set[str]:
        return {_name_key(bird.scientific_name), _name_key(bird.category_name), _name_key(bird.common_name)} - {""}

    return not names(confirmed).isdisjoint(names(named))


async def owner_confirmed_sql(db: aiosqlite.Connection, alias: str = "d") -> str:
    """``is_owner_confirmed`` as a SQL condition on detection columns under ``alias``.

    The function is registered on the connection that runs the query. It reads the configured
    unknown labels when called, so it is not declared deterministic to SQLite; within one
    statement it answers the same for the same row.
    """
    await db.create_function(OWNER_NAMED_SPECIES_SQL_FUNCTION, 2, owner_named_species)
    return (
        f"({alias}.manual_tagged = 1 AND "
        f"{OWNER_NAMED_SPECIES_SQL_FUNCTION}({alias}.display_name, {alias}.category_name) = 1)"
    )
