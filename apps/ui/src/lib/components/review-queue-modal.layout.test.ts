import { describe, expect, it } from 'vitest';
import modalSource from './ReviewQueueModal.svelte?raw';
import dashboardSource from '../pages/Dashboard.svelte?raw';

describe('review queue walk-through', () => {
    it('is its own flow rather than the detection modal', () => {
        expect(dashboardSource).toContain('<ReviewQueueModal');
        expect(dashboardSource).toContain('reviewSessionOpen = true');
        // Working the queue must not bounce the user to Explorer.
        expect(dashboardSource).not.toContain("onreviewall={() => onnavigate?.('/events')}");
    });

    it('behaves as a dialog: labelled, trapped, escapable', () => {
        expect(modalSource).toContain('role="dialog"');
        expect(modalSource).toContain('aria-modal="true"');
        expect(modalSource).toContain('aria-labelledby="review-session-title"');
        expect(modalSource).toContain('trapFocus(dialogEl)');
        expect(modalSource).toContain("event.key === 'Escape'");
        expect(modalSource).toContain('use:portal');
    });

    it('states position, progress and the completed summary', () => {
        expect(modalSource).toContain('dashboard.review_session.position');
        expect(modalSource).toContain('dashboard.review_session.summary');
        expect(modalSource).toContain('motion-reduce:transition-none');
    });

    it('offers species this feeder sees before the full label list', () => {
        expect(modalSource).toContain('speciesPickerHeading(searching, $_)');
        // The alphabetical head of an 11,000-label list is invertebrates, not birds.
        expect(modalSource).not.toContain('labels.slice(0, 8)');
    });

    it('offers the same feeder list as "Pick a different species" (#503)', () => {
        // One source for every picker: the feeder's own species, most visits first.
        // Today's sightings alone left the queue offering two species on a feeder with forty.
        expect(modalSource).toContain('fetchFeederSpecies()');
        expect(modalSource).toContain('withoutCurrentSpecies(');
        expect(modalSource).toContain('speciesPickerNames(');
        expect(modalSource).toContain('feederSpeciesEmptyNote(');
        expect(dashboardSource).not.toContain('recentSpecies');
        expect(dashboardSource).not.toContain('suggestions=');
    });

    it('keeps the chosen saved photograph while reading candidate framing metadata', () => {
        expect(modalSource).toContain('fetchSnapshotCandidates');
        expect(modalSource).toContain('fetchSnapshotCandidates(eventId, controller.signal)');
        expect(modalSource).toContain('controller.abort()');
        expect(modalSource).toContain('getSnapshotUrl(session.current.frigate_event)');
        expect(modalSource).toContain('sources={photographSources}');
        expect(modalSource).toContain('sources={wholeSceneSources}');
        expect(modalSource).toContain('findMatchingFullFrameCandidate, sameFrameCropCandidates');
        expect(modalSource).toMatch(
            /findMatchingFullFrameCandidate\(\s*response\.candidates \?\? \[\],\s*photograph\?\.candidate_id \?\? null\s*\)/
        );
        // Crops only exist for scanned events, so their absence is stated, not hidden.
        expect(modalSource).toContain('dashboard.review_session.no_crop');
    });

    it('peeks at the whole scene like the detection record, with no switch and no strategy name (#256)', () => {
        expect(modalSource).toContain("import { WholeScenePeek } from '../utils/whole-scene-peek.svelte'");
        expect(modalSource).toContain('data-review-whole-scene-peek');
        expect(modalSource).toContain('onmouseenter={wholeScene.enter}');
        expect(modalSource).toContain('onfocus={wholeScene.show}');
        expect(modalSource).toContain('onclick={wholeScene.toggle}');
        expect(modalSource).toContain('wholeScene.measure(sceneEl, wholeSceneCrops[0]?.crop_box, otherCropBoxes)');
        expect(modalSource).toContain('data-review-other-bird-outline');
        expect(modalSource).toContain('detection.whole_scene_chip_pinned');
        expect(modalSource).not.toContain('dashboard.review_session.crop\'');
        expect(modalSource).not.toContain('dashboard.review_session.full_frame');
        // "sliced_2x2" is how the crop was found, not something a reviewer decides with.
        expect(modalSource).not.toContain('crop_strategy');
        // Escape unpins before it closes the queue.
        expect(modalSource).toMatch(/if \(wholeScene\.pinned\) \{\s*wholeScene\.reset\(\);\s*return;/);
    });

    it('shows visit frames in an inspection-only strip focused on uncertain birds, without photo-choice mutations', () => {
        expect(modalSource).toContain("import FrameStrip from './FrameStrip.svelte'");
        expect(modalSource).toContain('groupCandidatesIntoMoments(candidates.filter(');
        expect(modalSource).toContain('item.thumbnail_url || item.image_url || item.candidate_id === currentCandidateId');
        expect(modalSource).toContain('data-review-frame-strip');
        expect(modalSource).toContain('current={activeMoment}');
        expect(modalSource).toContain('mode="inspect"');
        expect(modalSource).toContain('oninspect={inspectMoment}');
        expect(modalSource).toContain('partitionReviewMoments(');
        expect(modalSource).toContain('data-review-other-birds-toggle');
        expect(modalSource).toContain('reviewFocus={true}');
        expect(modalSource).toContain('singleUncertainBirdToSync(');
        // Photo curation belongs on the full record, not inside Needs your call.
        expect(modalSource).not.toContain('applySnapshotCandidate');
        expect(modalSource).not.toContain('dismissSnapshotCandidate');
        // Regeneration stays on the full record, where the scan's status is shown.
        expect(modalSource).not.toContain('onregenerate=');
    });

    it('keeps the media block its own height on phones so it never overlaps the rail', () => {
        expect(modalSource).toContain('flex min-h-0 flex-1 flex-col overflow-y-auto md:grid');
        expect(modalSource).toContain('flex shrink-0 flex-col bg-slate-950 md:min-h-0 md:justify-center');
        expect(modalSource).toContain('flex flex-col gap-3 p-4 md:min-h-0 md:overflow-y-auto');
    });

    it('keeps a visible species heading below the photograph in the review queue (#481)', () => {
        const heading = modalSource.match(/<div[^>]*data-review-species-heading[^>]*>([\s\S]*?)<\/div>/)?.[1];
        expect(heading).toBeDefined();
        expect(heading).toMatch(/<h3[^>]*>\s*\{naming.primary\}\s*<\/h3>/);
        // No class hides or lifts it out of flow; decorative separators may still be aria-hidden.
        expect(heading).not.toMatch(/class="[^"]*\b(hidden|absolute)\b/);
        expect(modalSource.indexOf('data-review-species-heading')).toBeGreaterThan(modalSource.indexOf('sources={photographSources}'));
        expect(modalSource.indexOf('data-review-species-heading')).toBeLessThan(modalSource.indexOf('data-review-frame-strip'));
    });

    it('uses the record naming preferences for each current queue item', () => {
        expect(modalSource).toMatch(/\$birdNames\(current,\s*settingsStore.displayCommonNames,\s*settingsStore.scientificNamePrimary\)/);
        expect(modalSource).toContain('{#if naming.secondary}');
        expect(modalSource).toContain('{naming.secondary}');
    });

    it('offers a way out of every item, including one that is not a bird', () => {
        expect(modalSource).toContain('dashboard.review_session.skip');
        expect(modalSource).toContain('dashboard.review_session.not_a_bird');
        expect(modalSource).toContain('dashboard.review_session.full_record');
    });

    it('can delete a detection that was never a bird, and says it is permanent (#375)', () => {
        // Frigate fires on rocks. Hiding keeps the record, which is right for a real bird
        // mis-scored, but wrong for a rock, and reaching Explorer to delete broke the queue flow.
        expect(modalSource).toContain('ondelete');
        expect(modalSource).toContain('dashboard.review_session.delete');
        // The one copy already used for this, which names the loss and offers hiding instead.
        expect(modalSource).toContain('actions.confirm_delete');
        // Destructive work is not styled like the neutral way out beside it.
        expect(modalSource).toContain('text-red-700');
        expect(dashboardSource).toContain('ondelete={(detection) => whileWriting(detection, () => deleteFromQueue(detection))}');
        expect(dashboardSource).toContain('async function deleteFromQueue');
    });

    it('keeps hiding as the non-destructive option beside deleting', () => {
        // Deleting must not replace hiding: a real bird scored badly should still be hideable.
        expect(modalSource).toContain('dashboard.review_session.not_a_bird');
        expect(modalSource).toContain('onhide(current)');
    });

    it('ends with an honest summary rather than silently closing', () => {
        expect(modalSource).toContain('dashboard.review_session.done');
        expect(modalSource).toContain('dashboard.review_session.skipped_note');
    });

    it('degrades when a snapshot is missing instead of showing a hole', () => {
        expect(modalSource).toContain("import MediaImage from './MediaImage.svelte'");
        // The saved photograph first, then the camera's thumbnail of the same capture.
        expect(modalSource).toMatch(
            /getSnapshotUrl\(session\.current\.frigate_event\)[^\]]*getThumbnailUrl\(session\.current\.frigate_event[,)]/
        );
    });

    it('says why the item needs a person in words, under one heading, with species as hairline rows', () => {
        const reason = modalSource.match(/<p[^>]*data-review-reason[^>]*>([\s\S]*?)<\/p>/)?.[1];
        expect(reason).toContain('bg-attention-500');
        // Each visit states its own reason, from the rule the Dashboard card uses for the same visit.
        expect(reason).toContain('$_(reasonNote.key');
        expect(modalSource).toContain('reviewReasonFor(current, reasons)');
        expect(modalSource).not.toContain("?? 'low_score'");
        expect(modalSource).not.toContain('dashboard.review_session.what_is_it');
        // Rows inside a list are split by hairlines, not nested cards (layout-patterns §6).
        expect(modalSource).toMatch(/<ul\s+class="[^"]*divide-y[^"]*"\s+aria-labelledby="review-species-choices"/);
        expect(modalSource).not.toContain('rounded-xl border border-slate-200 px-3 py-2 text-left');
    });

    it('bands the score like every other surface and labels it for screen readers', () => {
        // Over the dark media surface, from the shared helper (utils/score-tone.ts).
        expect(modalSource).toContain('{SCORE_TEXT_ON_MEDIA[scoreBand(current.score)]}');
        expect(modalSource).toContain("$_('detection.confidence', { default: 'Confidence' })");
        expect(modalSource).not.toContain('font-semibold text-accent-300');
    });

    it('closes from a labelled icon button and shows progress on every screen size', () => {
        expect(modalSource).toContain("<DialogCloseButton class={decisionText ? 'ml-auto sm:ml-0' : 'ml-auto'} onclick={onclose} />");
        expect(modalSource).toContain('absolute inset-x-0 -bottom-px h-0.5');
        expect(modalSource).not.toContain('hidden h-1.5 w-32');
    });

    it('fills a phone like the detection record and floats as the same dialog from sm up', () => {
        const dialog = modalSource.match(/<div\s+bind:this=\{dialogEl\}[\s\S]*?class="([^"]*)"/)?.[1] ?? '';
        expect(dialog).toContain('max-h-dvh');
        expect(dialog).toContain('rounded-none');
        expect(dialog).toContain('sm:max-h-[92vh]');
        expect(dialog).toContain('sm:rounded-2xl');
        expect(dialog).toContain('max-w-5xl');
        expect(dialog).toContain('bg-surface');
        expect(modalSource).toContain('bg-slate-950/70 p-0 backdrop-blur-xs sm:p-4');
    });

    it('states the position beside the title in one header row', () => {
        const position = modalSource.match(/<p[^>]*data-review-position[^>]*>/)?.[0] ?? '';
        expect(position).toContain('tabular-nums');
        expect(modalSource.indexOf('data-review-position')).toBeGreaterThan(modalSource.indexOf('id="review-session-title"'));
        expect(modalSource).toMatch(/<div class="flex min-w-0 items-baseline[^"]*">\s*<h2 id="review-session-title"/);
    });

    it('flags the reason with the amber tint flagged rows use, not a nested card', () => {
        // attention-* is the amber that means a person is needed, in every theme (layout-patterns §1.3).
        const reason = modalSource.match(/<p[^>]*data-review-reason[^>]*>/)?.[0] ?? '';
        expect(reason).toContain('bg-attention-50');
        expect(reason).toContain('dark:bg-attention-500/10');
        expect(reason).not.toMatch(/\brounded|\bborder\b|\bshadow/);
    });

    it('keeps one repeated Identify quiet until its row is pointed at or focused', () => {
        const identify = modalSource.match(/<span class="([^"]*)">\s*\{\$_\('dashboard\.field_log\.identify'/)?.[1] ?? '';
        expect(identify).toContain('text-slate-600');
        expect(identify).toContain('group-hover:text-brand-700');
        expect(identify).toContain('group-focus-visible:text-brand-700');
    });

    it('opens the full record from beneath the photograph, after Close in focus order', () => {
        const fullRecord = modalSource.indexOf("'dashboard.review_session.full_record'");
        expect(fullRecord).toBeGreaterThan(modalSource.indexOf("aria-label={$_('common.close', { default: 'Close' })}"));
        expect(fullRecord).toBeGreaterThan(modalSource.indexOf('data-review-species-heading'));
        expect(fullRecord).toBeLessThan(modalSource.indexOf('data-review-frame-strip'));
        const actions = modalSource.match(/<div[^>]*data-review-actions[^>]*>([\s\S]*?)<!-- The decision comes first/)?.[1] ?? '';
        expect(actions).not.toContain('full_record');
    });

    it('keeps the decisions in reach on a phone without covering the rail on wider screens', () => {
        const actions = modalSource.match(/<div[^>]*data-review-actions[^>]*>/)?.[0] ?? '';
        expect(actions).toContain('sticky bottom-0');
        expect(actions).toContain('md:static');
        expect(actions).toContain('border-t');
    });

    it('marks a clear queue with the success scale, which every theme keeps green', () => {
        expect(modalSource).not.toContain('emerald');
        expect(modalSource).toContain('bg-success-100 text-success-700');
    });

    it('says what the last decision saved and offers Undo until the next one or closing (#1179)', () => {
        // The line rides the header, so the capture below never moves for it.
        const header = modalSource.slice(modalSource.indexOf('id="review-session-title"'), modalSource.indexOf('<DialogCloseButton'));
        expect(header).toContain('data-review-decision');
        expect(header).toContain("$_('common.undo'");
        expect(header).toContain('aria-describedby="review-decision-status"');
        // Announced politely, from a region that exists before the first decision.
        expect(modalSource).toMatch(/id="review-decision-status" class="sr-only" aria-live="polite"/);
        // Each decision kind the dialog makes records its undo; deleting cannot be undone.
        for (const kind of ["kind: 'saved'", "kind: 'hidden'", "kind: 'blocked'"]) expect(modalSource).toContain(kind);
        expect(modalSource).toContain('lastDecision = null;');
        // Undo takes the owner back to the capture, in the walkthrough as it stood before the decision.
        expect(modalSource).toContain('returnTo(decision.before, decision.eventId');
        // Nothing times it out while someone is reading it.
        expect(modalSource).not.toContain('setTimeout(() => { lastDecision');
        expect(modalSource).not.toMatch(/setTimeout\([^)]*undo/i);
        for (const key of ['decision_saved', 'decision_hidden', 'decision_blocked', 'decision_undone', 'undo_changed', 'undo_unavailable', 'undo_failed']) {
            expect(modalSource).toContain(`dashboard.review_session.${key}`);
        }
        expect(dashboardSource).toContain('onundo={(detection, token) => whileWriting(detection, () => undoFromQueue(detection, token))}');
        expect(dashboardSource).toContain('await undoOwnerDecision(detection, undoToken)');
    });
});
