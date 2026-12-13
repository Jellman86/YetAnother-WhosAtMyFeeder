"""Pure unit tests for new-species review queue eligibility (#1270)."""

from datetime import date, datetime, timedelta

from app.utils.new_species import (
    SpeciesIdentity,
    canonical_keys_for_identity,
    history_row_matches_candidate,
    is_new_species_candidate,
    normalize_species_key,
)

NOW = datetime(2026, 12, 13, 15, 0, 0)
CUTOFF = NOW - timedelta(days=14)


def test_single_day_burst_stays_eligible_regardless_of_detection_count():
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=NOW - timedelta(hours=2),
            first_seen_cutoff=CUTOFF,
            live_days={date(2026, 12, 13)},
            max_days=3,
        )
        is True
    )


def test_three_distinct_days_stays_eligible_and_fourth_day_establishes():
    three_days = {date(2026, 12, 11), date(2026, 12, 12), date(2026, 12, 13)}
    four_days = three_days | {date(2026, 12, 10)}

    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=NOW - timedelta(days=2),
            first_seen_cutoff=CUTOFF,
            live_days=three_days,
            max_days=3,
        )
        is True
    )
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=NOW - timedelta(days=3),
            first_seen_cutoff=CUTOFF,
            live_days=four_days,
            max_days=3,
        )
        is False
    )


def test_confirmed_species_is_never_eligible():
    assert (
        is_new_species_candidate(
            confirmed=True,
            first_seen=NOW - timedelta(hours=1),
            first_seen_cutoff=CUTOFF,
            live_days={date(2026, 12, 13)},
            max_days=3,
        )
        is False
    )


def test_live_first_seen_before_cutoff_is_excluded():
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=CUTOFF - timedelta(seconds=1),
            first_seen_cutoff=CUTOFF,
            live_days={date(2026, 11, 28)},
            max_days=3,
        )
        is False
    )


def test_sealed_day_before_cutoff_excludes_short_retention_regular():
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=NOW - timedelta(hours=3),
            first_seen_cutoff=CUTOFF,
            live_days={date(2026, 12, 13)},
            sealed_days={date(2026, 11, 20)},
            max_days=3,
        )
        is False
    )


def test_sealed_days_within_window_combine_with_live_days_without_double_counting_overlap():
    # Two live days + two sealed days with one overlapping boundary day = 3 distinct days.
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=NOW - timedelta(days=2),
            first_seen_cutoff=CUTOFF,
            live_days={date(2026, 12, 11), date(2026, 12, 12)},
            sealed_days={date(2026, 12, 10), date(2026, 12, 11)},
            max_days=3,
        )
        is True
    )
    # Adding one more non-overlapping sealed day pushes total to 4 distinct days.
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=NOW - timedelta(days=2),
            first_seen_cutoff=CUTOFF,
            live_days={date(2026, 12, 11), date(2026, 12, 12)},
            sealed_days={date(2026, 12, 9), date(2026, 12, 10)},
            max_days=3,
        )
        is False
    )


def test_lost_capture_before_cutoff_excludes_species():
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=NOW - timedelta(hours=2),
            first_seen_cutoff=CUTOFF,
            live_days={date(2026, 12, 13)},
            lost_days={date(2026, 11, 15)},
            lost_earliest_seen=NOW - timedelta(days=28),
            max_days=3,
        )
        is False
    )


def test_history_matching_handles_scientific_name_ids_and_unenriched_display_names():
    candidate = SpeciesIdentity(
        species_key=normalize_species_key("Coloeus monedula", "Eurasian Jackdaw"),
        display_name="Eurasian Jackdaw",
        scientific_name="Coloeus monedula",
        species_id=7056,
        taxa_id=144815,
    )
    renamed_same_species = SpeciesIdentity(
        species_key="corvus monedula",
        display_name="Eurasian Jackdaw",
        scientific_name="Corvus monedula",
        species_id=7056,
        taxa_id=None,
    )
    assert history_row_matches_candidate(candidate, renamed_same_species) is True

    different_species_same_common = SpeciesIdentity(
        species_key="passer montanus",
        display_name="Sparrow",
        scientific_name="Passer montanus",
        species_id=100,
        taxa_id=200,
    )
    house_sparrow = SpeciesIdentity(
        species_key="passer domesticus",
        display_name="Sparrow",
        scientific_name="Passer domesticus",
        species_id=101,
        taxa_id=201,
    )
    assert history_row_matches_candidate(house_sparrow, different_species_same_common) is False

    unenriched_live = SpeciesIdentity(
        species_key=normalize_species_key(None, "House Finch"),
        display_name="House Finch",
        scientific_name=None,
    )
    enriched_sealed = SpeciesIdentity(
        species_key=normalize_species_key("Haemorhous mexicanus", "House Finch"),
        display_name="House Finch",
        scientific_name="Haemorhous mexicanus",
    )
    assert history_row_matches_candidate(unenriched_live, enriched_sealed) is True

    localized_sealed = SpeciesIdentity(
        species_key=normalize_species_key("Haemorhous mexicanus", "Hausgimpel"),
        display_name="Hausgimpel",
        common_name="House Finch",
        scientific_name="Haemorhous mexicanus",
    )
    assert history_row_matches_candidate(unenriched_live, localized_sealed) is True


def test_explicit_local_cutoff_day_respects_non_utc_sealed_day():
    """A sealed day on the same local date as cutoff stays inside the window."""
    # Cutoff at 2026-11-29 02:00 UTC is 2026-11-28 18:00 in America/Los_Angeles (UTC-8).
    cutoff = datetime(2026, 11, 29, 2, 0, 0)
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=datetime(2026, 11, 29, 4, 0, 0),
            first_seen_cutoff=cutoff,
            live_days={date(2026, 11, 28)},
            sealed_days={date(2026, 11, 28)},
            cutoff_day=date(2026, 11, 28),
            max_days=3,
        )
        is True
    )
    assert (
        is_new_species_candidate(
            confirmed=False,
            first_seen=datetime(2026, 11, 29, 4, 0, 0),
            first_seen_cutoff=cutoff,
            live_days={date(2026, 11, 28)},
            sealed_days={date(2026, 11, 27)},
            cutoff_day=date(2026, 11, 28),
            max_days=3,
        )
        is False
    )


def test_canonical_keys_for_identity_synthesizes_all_tiers():
    identity = SpeciesIdentity(
        species_key="coloeus monedula",
        canonical_key="species:7056",
        display_name="Eurasian Jackdaw",
        scientific_name="Coloeus monedula",
        species_id=7056,
        taxa_id=144815,
    )
    assert canonical_keys_for_identity(identity) == {
        "species:7056",
        "taxon:144815",
        "name:coloeus monedula",
        "label:eurasian jackdaw",
    }


def test_history_matching_supports_cross_tier_canonical_keys_without_label_collision():
    candidate = SpeciesIdentity(
        species_key="carduelis carduelis",
        canonical_key="species:7200",
        display_name="European Goldfinch",
        scientific_name="Carduelis carduelis",
        species_id=7200,
        taxa_id=4200,
    )
    taxon_only_sealed = SpeciesIdentity(
        species_key="stieglitz",
        canonical_key="taxon:4200",
        display_name="Stieglitz",
        scientific_name=None,
    )
    name_only_sealed = SpeciesIdentity(
        species_key="stieglitz",
        canonical_key="name:carduelis carduelis",
        display_name="Stieglitz",
        scientific_name=None,
    )
    assert history_row_matches_candidate(candidate, taxon_only_sealed) is True
    assert history_row_matches_candidate(candidate, name_only_sealed) is True

    # Two distinct scientific species with the same display name still must not collide.
    tree_sparrow = SpeciesIdentity(
        species_key="passer montanus",
        canonical_key="species:100",
        display_name="Sparrow",
        scientific_name="Passer montanus",
        species_id=100,
        taxa_id=200,
    )
    house_sparrow = SpeciesIdentity(
        species_key="passer domesticus",
        canonical_key="species:101",
        display_name="Sparrow",
        scientific_name="Passer domesticus",
        species_id=101,
        taxa_id=201,
    )
    assert history_row_matches_candidate(house_sparrow, tree_sparrow) is False
