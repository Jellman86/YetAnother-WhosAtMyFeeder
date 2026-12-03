"""A save of the blocked lists applies only the tab's own edits, so a change made elsewhere is kept.

A Settings tab holds the lists it loaded. Block this species in Needs your call, its Undo, or another
tab can change the saved list meanwhile; writing the tab's whole copy back would silently undo that.
Given what the tab loaded, only what it added or removed since is applied to the list saved now.
"""

from app.config_models import BlockedSpeciesEntry
from app.utils.blocked_species import apply_blocked_list_edits

ROBIN = BlockedSpeciesEntry(scientific_name="Erithacus rubecula", common_name="European Robin", taxa_id=13094)
PIGEON = BlockedSpeciesEntry(scientific_name="Columba livia", common_name="Rock Pigeon", taxa_id=3017)
STARLING = BlockedSpeciesEntry(scientific_name="Sturnus vulgaris", common_name="Common Starling", taxa_id=14850)


def test_an_unchanged_list_keeps_a_block_added_elsewhere():
    assert apply_blocked_list_edits(current=[ROBIN, PIGEON], loaded=[ROBIN], edited=[ROBIN]) == [ROBIN, PIGEON]


def test_an_unchanged_list_keeps_a_block_undone_elsewhere():
    assert apply_blocked_list_edits(current=[], loaded=[ROBIN], edited=[ROBIN]) == []


def test_the_tabs_own_addition_lands_beside_a_block_added_elsewhere():
    assert apply_blocked_list_edits(current=[ROBIN, PIGEON], loaded=[ROBIN], edited=[ROBIN, STARLING]) == [
        ROBIN,
        PIGEON,
        STARLING,
    ]


def test_the_tabs_own_removal_lands_without_undoing_a_block_added_elsewhere():
    assert apply_blocked_list_edits(current=[ROBIN, PIGEON], loaded=[ROBIN], edited=[]) == [PIGEON]


def test_an_addition_already_saved_elsewhere_is_not_repeated():
    assert apply_blocked_list_edits(current=[ROBIN, PIGEON], loaded=[ROBIN], edited=[ROBIN, PIGEON]) == [
        ROBIN,
        PIGEON,
    ]


def test_a_species_re_added_by_the_tab_after_being_undone_elsewhere_stays_unblocked():
    # The tab never touched the robin; the undo made elsewhere is the newer decision.
    assert apply_blocked_list_edits(current=[PIGEON], loaded=[ROBIN, PIGEON], edited=[ROBIN, PIGEON, STARLING]) == [
        PIGEON,
        STARLING,
    ]


def test_legacy_labels_follow_the_same_rule():
    assert apply_blocked_list_edits(current=["sparrow", "crow"], loaded=["sparrow"], edited=[]) == ["crow"]
