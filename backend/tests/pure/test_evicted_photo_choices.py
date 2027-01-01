"""Which saved photo choices outlive their files (#1398)."""

import copy
import random

from app.services.counted_bird_identity import resolve_bird_identities
from app.services.evicted_photo_choices import unneeded_photo_choices


def choice(candidate_id, mode="model_crop", *, frame=1, sha=None, selected=False, dismissed=False, box=None):
    return {
        "candidate_id": candidate_id,
        "source_mode": mode,
        "clip_variant": "event",
        "frame_index": frame,
        "content_sha256": sha,
        "selected": selected,
        "dismissed": dismissed,
        "crop_box": box,
    }


def bird(candidate_id="elsewhere", *, frame=1):
    return {"candidate_id": candidate_id, "clip_variant": "event", "frame_index": frame}


def test_a_visit_without_counted_birds_keeps_only_the_photo_in_use_and_removed_ones():
    choices = [
        choice("in-use", selected=True),
        choice("removed", dismissed=True),
        choice("crop"),
        choice("scene", "full_frame", sha="a"),
        choice("hint", "frigate_hint_crop"),
    ]
    assert unneeded_photo_choices(choices, []) == {"crop", "scene", "hint"}


def test_a_counted_bird_keeps_its_own_choice_and_the_scene_it_was_counted_in():
    choices = [
        choice("bird-crop"),
        choice("same-moment-crop"),
        choice("scene", "full_frame", sha="a"),
        choice("hint", "frigate_hint_crop"),
        choice("other-scene", "full_frame", frame=2, sha="b"),
        choice("other-hint", "frigate_hint_crop", frame=2),
    ]
    assert unneeded_photo_choices(choices, [bird("bird-crop")]) == {"same-moment-crop", "other-scene", "other-hint"}


def test_a_second_choice_of_the_counted_picture_stays_because_it_makes_the_match_ambiguous():
    choices = [choice("scene", "full_frame", sha="a"), choice("twin", "full_frame", frame=2, sha="a")]
    assert unneeded_photo_choices(choices, [bird()]) == set()


def test_pictures_without_a_fingerprint_are_not_twins():
    choices = [choice("scene", "full_frame"), choice("old", "full_frame", frame=2)]
    assert unneeded_photo_choices(choices, [bird()]) == {"old"}


def test_counted_birds_are_named_the_same_after_the_unneeded_choices_go():
    rng = random.Random(1398)
    boxes = [[0, 0, 100, 100], [2, 2, 98, 98], [60, 60, 200, 200], [300, 300, 400, 400]]
    borrowed = ambiguous = 0
    for _ in range(4000):
        birds = [
            {
                **bird(f"c{index}", frame=rng.randint(1, 3)),
                "crop_box": rng.choice(boxes),
                "species": "Unknown Bird",
                "classifier_label": rng.choice(["Parus major", "Rook"]),
                "classifier_score": rng.choice([0.2, 0.9]),
                "manual_species": None,
                "is_hidden": False,
            }
            for index in range(rng.randint(1, 3))
        ]
        choices = [
            choice(
                f"c{index}",
                rng.choice(["model_crop", "full_frame", "full_frame", "frigate_hint_crop"]),
                frame=rng.randint(1, 4),
                sha=rng.choice(["a" * 64, "b" * 64, None]),
                box=rng.choice(boxes),
            )
            for index in range(rng.randint(1, 8))
        ]
        visit = {"category_name": "Parus major", "scientific_name": "Parus major", "score": 0.9}
        if rng.random() < 0.6:
            visit["classification_input"] = {
                "source": "frigate_snapshot",
                "is_cropped": True,
                "frame_size": [500, 500],
                "box": rng.choice(boxes),
                "frame_sha256": "a" * 64,
            }
        gone = unneeded_photo_choices(choices, birds)
        kept = [item for item in choices if item["candidate_id"] not in gone]
        before = resolve_bird_identities(copy.deepcopy(birds), choices, dict(visit), threshold=0.7)
        after = resolve_bird_identities(copy.deepcopy(birds), kept, dict(visit), threshold=0.7)
        assert after == before
        borrowed += any(item["identity_source"] == "visit" for item in before)
        ambiguous += bool(gone) and not any(item["tracked"] for item in before)
    # The comparison means nothing unless both outcomes really occur.
    assert borrowed > 50 and ambiguous > 50
