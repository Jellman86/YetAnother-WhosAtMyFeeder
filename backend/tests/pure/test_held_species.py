"""Pure decision rules for species always held for manual review (#1389)."""

from datetime import datetime, timezone
from types import SimpleNamespace
import json
from pathlib import Path

import pytest

from app.config import Settings
from app.config_loader import load_settings_instance
from app.config_models import BlockedSpeciesEntry
from app.services.held_species import SpeciesNames, matching_entries
from app.utils.blocked_species import apply_blocked_list_edits, blocked_species_identity
from app.utils.decision_undo import DECISION_COLUMNS
from app.utils.public_access import public_event_visible

PINE_SISKIN = BlockedSpeciesEntry(scientific_name="Spinus pinus", common_name="Pine Siskin", taxa_id=145310)
HOUSE_FINCH = BlockedSpeciesEntry(scientific_name="Haemorhous mexicanus", common_name="House Finch", taxa_id=558425)


CATALOGUE = {"spinus pinus": 777, "carduelis pinus": 777, "haemorhous mexicanus": 888}
AMERICAN_ROBIN = BlockedSpeciesEntry(scientific_name="Turdus migratorius", common_name="Robin", taxa_id=12727)


def _held(species: SpeciesNames, *entries: BlockedSpeciesEntry, catalogue: dict[str, int] = CATALOGUE) -> bool:
    return bool(
        matching_entries(
            list(entries) or [PINE_SISKIN],
            species,
            identity_of=lambda name: catalogue.get((name or "").casefold()),
        )
    )


@pytest.mark.parametrize(
    "species",
    [
        SpeciesNames("Pine Siskin"),
        SpeciesNames("Pine Siskin (Adult Male)"),
        SpeciesNames("Spinus pinus"),
        SpeciesNames("Tarin des pins", scientific_name="Spinus pinus"),
        SpeciesNames("Fichtenzeisig", taxa_id=145310),
        SpeciesNames("マツノキヒワ", other_names=("Pine Siskin",)),
        SpeciesNames("Carduelis pinus", scientific_name="Carduelis pinus"),
        SpeciesNames("Carduelis pinus", species_id=777),
    ],
    ids=["common", "plumage", "scientific", "french", "german by taxon", "other name", "synonym", "catalogue id"],
)
def test_a_species_is_held_under_any_name_it_has(species):
    assert _held(species)


@pytest.mark.parametrize(
    "species",
    [
        SpeciesNames("House Finch", "Haemorhous mexicanus", "House Finch", 558425),
        SpeciesNames("House Finch"),
        SpeciesNames("Unknown Bird"),
        SpeciesNames(""),
    ],
)
def test_another_bird_is_not_held(species):
    assert not _held(species)


def test_two_species_that_share_a_common_name_are_told_apart():
    european = SpeciesNames("Robin", scientific_name="Erithacus rubecula", common_name="Robin", taxa_id=13094)
    catalogue = {"turdus migratorius": 1, "erithacus rubecula": 2}

    assert not _held(european, AMERICAN_ROBIN, catalogue=catalogue)
    assert _held(SpeciesNames("Robin", scientific_name="Turdus migratorius"), AMERICAN_ROBIN, catalogue=catalogue)


def test_two_known_taxon_ids_tell_birds_apart_when_the_catalogue_cannot():
    """Both are called Robin, and neither scientific name is in the catalogue."""
    european = SpeciesNames("Robin", scientific_name="Erithacus rubecula", common_name="Robin", taxa_id=13094)
    assert not _held(european, AMERICAN_ROBIN, catalogue={})
    assert not _held(SpeciesNames("Robin", common_name="Robin", taxa_id=13094), AMERICAN_ROBIN)

    # One id alone settles nothing, so the shared name still counts.
    assert _held(SpeciesNames("Robin", common_name="Robin"), AMERICAN_ROBIN, catalogue={})


def test_a_species_that_changed_its_taxon_id_is_still_the_catalogues_one_bird():
    renamed = SpeciesNames("Carduelis pinus", scientific_name="Carduelis pinus", taxa_id=9999)
    assert _held(renamed, PINE_SISKIN)


def test_matching_returns_every_entry_that_names_the_bird_so_unmarking_leaves_none():
    synonym = BlockedSpeciesEntry(scientific_name="Carduelis pinus", common_name=None, taxa_id=None)
    found = matching_entries(
        [PINE_SISKIN, HOUSE_FINCH, synonym],
        SpeciesNames("Pine Siskin", "Spinus pinus", "Pine Siskin", 145310),
        identity_of=lambda name: CATALOGUE.get((name or "").casefold()),
    )
    assert found == [PINE_SISKIN, synonym]


def test_config_loads_held_species_and_notify_on_held_species_defaults(tmp_path: Path):
    default_path = tmp_path / "defaults.json"
    default_path.write_text(json.dumps({"frigate": {"frigate_url": "http://frigate:5000"}}), encoding="utf-8")
    defaults = load_settings_instance(Settings, default_path)
    assert defaults.classification.held_species == []
    assert defaults.classification.notify_on_held_species is False

    custom_path = tmp_path / "custom.json"
    custom_path.write_text(
        json.dumps(
            {
                "frigate": {"frigate_url": "http://frigate:5000"},
                "classification": {
                    "held_species": [
                        {"scientific_name": "Spinus pinus", "common_name": "Pine Siskin", "taxa_id": 145310}
                    ],
                    "notify_on_held_species": True,
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = load_settings_instance(Settings, custom_path)
    assert loaded.classification.held_species == [PINE_SISKIN]
    assert loaded.classification.notify_on_held_species is True


def test_held_species_base_merge_preserves_concurrent_species_modal_toggle():
    merged = apply_blocked_list_edits(
        current=[PINE_SISKIN],
        loaded=[],
        edited=[HOUSE_FINCH],
        identity=blocked_species_identity,
    )
    assert merged == [PINE_SISKIN, HOUSE_FINCH]


def test_public_event_visible_rejects_held_for_review_captures():
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    held_event = SimpleNamespace(is_hidden=False, held_for_review=True, detection_time=now.replace(tzinfo=None))
    visible_event = SimpleNamespace(is_hidden=False, held_for_review=False, detection_time=now.replace(tzinfo=None))

    assert public_event_visible(held_event, now=now) is False
    assert public_event_visible(visible_event, now=now) is True


def test_decision_columns_track_held_for_review_for_undo():
    assert "held_for_review" in DECISION_COLUMNS
