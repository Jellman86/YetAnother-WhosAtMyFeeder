import pytest

from app.config import settings
from app.utils.owner_confirmation import BirdIdentity, is_owner_confirmed, is_same_bird, owner_named_species


@pytest.mark.parametrize(
    "display_name,category_name,expected",
    [
        ("Turdus merula", "Turdus merula", True),
        ("  Eurasian Blackbird ", None, True),
        ("Unknown Bird", "Unknown Bird", False),
        ("unknown bird", "Turdus merula", False),
        ("", "Turdus merula", False),
        (None, None, False),
        ("Background", "background", False),
        ("Turdus merula", "background", False),
        ("Thrushes and allies", "Turdidae", False),
        ("Life", "Life", False),
        ("Unknown  Bird", None, False),
        ("Turdus merula", "Unknown\tBird", False),
        ("Thrushes and\tallies", None, False),
        ("Turdus merula", "Thrushes and\tallies", False),
        ("UNKNOWN BIRD", None, False),
    ],
)
def test_a_person_confirms_only_a_named_species(display_name, category_name, expected):
    assert is_owner_confirmed(True, display_name, category_name) is expected


def test_a_model_label_without_an_owner_pick_is_not_a_confirmation():
    assert is_owner_confirmed(False, "Turdus merula", "Turdus merula") is False
    assert is_owner_confirmed(None, "Turdus merula", "Turdus merula") is False


def test_configured_unknown_labels_never_confirm(monkeypatch):
    monkeypatch.setattr(settings.classification, "unknown_bird_labels", ["Nothing here"])
    assert is_owner_confirmed(True, "Nothing here", "Nothing here") is False
    assert owner_named_species("Nothing  HERE", None) == 0


def test_the_sql_function_answers_as_the_presenter_does():
    assert owner_named_species("Turdus merula", "Turdus merula") == 1
    assert owner_named_species("Turdus merula", None) == 1
    assert owner_named_species("Unknown\u00a0Bird", None) == 0
    assert owner_named_species(None, "Turdus merula") == 0


SPARROW = BirdIdentity(9, 13858, "Passer domesticus", "Passer domesticus", "House Sparrow")


@pytest.mark.parametrize(
    ("confirmed", "named", "same"),
    [
        (SPARROW, SPARROW, True),
        # One species under an older scientific name, or without its ids.
        (
            BirdIdentity(42, 792990, "Dryobates pubescens", "Dryobates pubescens", "Downy Woodpecker"),
            BirdIdentity(42, 792990, "Picoides pubescens", "Picoides pubescens", "Downy Woodpecker"),
            True,
        ),
        (SPARROW, BirdIdentity(scientific_name="passer  domesticus", category_name="House Sparrow"), True),
        # Names could not be looked up for one of them.
        (SPARROW, BirdIdentity(category_name="House Sparrow"), True),
        (BirdIdentity(category_name="House Sparrow"), SPARROW, True),
        # Two species that share a common name.
        (
            BirdIdentity(None, None, "Erithacus rubecula", "Robin", "Robin"),
            BirdIdentity(None, None, "Turdus migratorius", "Robin", "Robin"),
            False,
        ),
        (SPARROW, BirdIdentity(10, 13988, "Prunella modularis", "Prunella modularis", "Dunnock"), False),
        (SPARROW, BirdIdentity(category_name="Dunnock"), False),
        # Missing names are not a match.
        (
            BirdIdentity(scientific_name="", category_name="Dunnock", common_name=""),
            BirdIdentity(scientific_name="", category_name="House Sparrow", common_name=""),
            False,
        ),
    ],
)
def test_a_model_agrees_with_the_owner_about_the_bird_not_its_spelling(confirmed, named, same):
    assert is_same_bird(confirmed, named) is same
