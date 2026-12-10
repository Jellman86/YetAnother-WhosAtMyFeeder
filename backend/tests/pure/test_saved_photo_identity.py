from app.services.saved_photo_identity import SavedPhoto, resolve_saved_photo

EARLIER = "evt__retained_snapshot__aaaaaaaaaaaa"
SCENE = "evt__full_frame__f150__bbbbbbbbbb"
CROP = "evt__model_crop__f150__cccccccccc"


def row(candidate_id: str, source: str, digest: str | None, *, selected: bool = False) -> dict:
    return {"candidate_id": candidate_id, "snapshot_source": source, "content_sha256": digest, "selected": selected}


def sidecar(source: str, digest: str | None, **choice) -> dict:
    return {"source": source, "image_sha256": digest, **choice}


def resolve(source: str | None, metadata: dict | None, rows: list[dict]) -> SavedPhoto:
    metadata = metadata or {}
    digest = metadata.get("image_sha256") or ("saved" if source else None)
    return resolve_saved_photo(source, metadata, rows, saved_digest=digest)


def test_an_owner_choice_of_an_earlier_camera_photo_is_that_photo_not_the_camera_snapshot():
    rows = [row(EARLIER, "frigate_snapshot", "red", selected=True), row(SCENE, "hq_candidate_full_frame", "green")]
    saved = resolve(
        "frigate_snapshot",
        sidecar("frigate_snapshot", "red", manual_selection=True, manual_candidate_id=EARLIER),
        rows,
    )
    assert saved == SavedPhoto(EARLIER, False, frozenset({EARLIER}))


def test_an_owner_reversion_to_the_camera_snapshot_protects_the_camera_snapshot():
    rows = [row(EARLIER, "frigate_snapshot", "blue"), row(SCENE, "hq_candidate_full_frame", "green")]
    saved = resolve(
        "frigate_snapshot",
        sidecar("frigate_snapshot", "blue", manual_selection=True, manual_candidate_id=None),
        rows,
    )
    assert saved == SavedPhoto(None, True, frozenset())


def test_a_named_choice_whose_row_now_holds_other_pixels_stays_protected_without_a_mark():
    rows = [row(CROP, "hq_candidate_model_crop", "new"), row(SCENE, "hq_candidate_model_crop", "other")]
    saved = resolve(
        "hq_candidate_model_crop",
        sidecar("hq_candidate_model_crop", "old", manual_selection=True, manual_candidate_id=CROP),
        rows,
    )
    assert saved.candidate_id is None
    assert CROP in saved.protected_candidate_ids


def test_an_automatic_camera_snapshot_does_not_protect_a_marked_copy_of_its_own_pixels():
    # The saved file holds these pixels, so removing the copy cannot remove the photo in use (#1233).
    rows = [row(EARLIER, "frigate_snapshot", "blue", selected=True)]
    saved = resolve("frigate_snapshot", sidecar("frigate_snapshot", "blue"), rows)
    assert saved == SavedPhoto(None, True, frozenset())


def test_an_automatic_camera_snapshot_still_protects_a_marked_row_with_other_pixels():
    rows = [row(EARLIER, "frigate_snapshot", "red", selected=True)]
    saved = resolve("frigate_snapshot", sidecar("frigate_snapshot", "blue"), rows)
    assert saved == SavedPhoto(None, True, frozenset({EARLIER}))


def test_an_older_owner_choice_follows_its_marked_row_with_the_saved_pixels():
    rows = [row(EARLIER, "frigate_snapshot", "red", selected=True), row(SCENE, "hq_candidate_full_frame", "green")]
    saved = resolve("frigate_snapshot", sidecar("frigate_snapshot", "red", manual_selection=True), rows)
    assert saved == SavedPhoto(EARLIER, False, frozenset({EARLIER}))


def test_an_older_reversion_is_not_moved_to_an_unmarked_copy_of_the_same_pixels():
    rows = [row(EARLIER, "frigate_snapshot", "blue")]
    saved = resolve("frigate_snapshot", sidecar("frigate_snapshot", "blue", manual_selection=True), rows)
    assert saved == SavedPhoto(None, None, frozenset({EARLIER}))


def test_the_unknown_source_does_not_discard_protection_for_a_named_candidate():
    rows = [row(EARLIER, "frigate_snapshot", "red", selected=True)]
    saved = resolve(
        None,
        sidecar("hq_candidate_full_frame", "red", manual_selection=True, manual_candidate_id=EARLIER),
        rows,
    )
    assert saved == SavedPhoto(EARLIER, False, frozenset({EARLIER}))


def test_a_generated_photo_is_found_by_its_pixels_before_its_shared_source():
    rows = [row(CROP, "hq_candidate_model_crop", "kept"), row(EARLIER, "hq_candidate_model_crop", "earlier")]
    saved = resolve("hq_candidate_model_crop", sidecar("hq_candidate_model_crop", "kept"), rows)
    assert saved == SavedPhoto(CROP, False, frozenset({CROP}))


def test_a_shared_source_without_pixel_evidence_marks_nothing_and_protects_every_match():
    rows = [row(CROP, "hq_candidate_model_crop", None), row(EARLIER, "hq_candidate_model_crop", None)]
    rows.append(row(SCENE, "hq_candidate_full_frame", None))
    saved = resolve("hq_candidate_model_crop", None, rows)
    assert saved == SavedPhoto(None, False, frozenset({CROP, EARLIER}))


def test_a_stale_selection_marker_cannot_disambiguate_unverified_photos_with_a_shared_source():
    rows = [row(CROP, "hq_candidate_model_crop", None, selected=True), row(EARLIER, "hq_candidate_model_crop", None)]
    saved = resolve("hq_candidate_model_crop", None, rows)
    assert saved == SavedPhoto(None, False, frozenset({CROP, EARLIER}))


def test_a_row_with_other_pixels_is_not_matched_by_source_alone():
    rows = [row(CROP, "hq_candidate_model_crop", "other")]
    saved = resolve("hq_candidate_model_crop", sidecar("hq_candidate_model_crop", "saved"), rows)
    assert saved == SavedPhoto(None, False, frozenset())


def test_with_nothing_saved_the_camera_snapshot_is_shown_unless_a_row_is_marked():
    assert resolve(None, None, [row(SCENE, "hq_candidate_full_frame", "g")]).as_recorded is True
    marked = resolve(None, None, [row(SCENE, "hq_candidate_full_frame", "g", selected=True)])
    assert marked == SavedPhoto(None, None, frozenset({SCENE}))
