import { describe, expect, it } from 'vitest';
import stripSource from './FrameStrip.svelte?raw';
import previewSource from './DetectionPreview.svelte?raw';
import filteredSource from './FilteredFramePreview.svelte?raw';
import popoutSource from '../utils/hover-popout.svelte.ts?raw';
import gardenPreviewSource from './GardenCapturePreview.svelte?raw';
import modalSource from './DetectionModal.svelte?raw';
import reviewSource from './ReviewQueueModal.svelte?raw';

describe('the frame strip is one ordered set of moments (#256)', () => {
    it('renders one thumbnail per moment and never a framing variant beside it', () => {
        expect(stripSource).toContain('{#each moments as moment, index (moment.key)}');
        expect(stripSource).not.toContain('source_mode');
        expect(stripSource).not.toContain('snapshot_source_');
        // The camera's own snapshot is a moment like the others, named as recorded.
        expect(stripSource).toContain('detection.snapshot_framing_as_recorded');
    });

    it('opens a comparison pop-out by hover and by keyboard, per the layout standard', () => {
        expect(stripSource).toContain('onpointerenter={(event) => hoverOpen(index, event)}');
        expect(stripSource).toContain('onfocusin={(event) => focusOpen(index, event)}');
        expect(stripSource).toContain('const CLOSE_GRACE_MS = 120;');
        expect(stripSource).toContain("event.key === 'Escape'");
        expect(stripSource).toContain('aria-expanded={openIndex === index}');
        expect(stripSource).toContain('motion-safe:animate-in');
        expect(stripSource).toContain('use:portal');
        // Escape closes the pop-out and not the record behind it.
        expect(stripSource).toContain('event.stopPropagation();\n            const index = openIndex;\n            hide(true);');
    });

    it('is reachable by keyboard although the panel lives outside the dialog\'s focus trap', () => {
        expect(stripSource).toContain("event.key !== 'ArrowDown' && event.key !== 'ArrowUp'");
        expect(stripSource).toContain('onkeydown={(event) => handleTriggerKeydown(event, index)}');
        expect(stripSource).toContain('onkeydown={handlePanelKeydown}');
        expect(stripSource).toContain("if (event.key === 'Tab' || event.key === 'Escape')");
        expect(stripSource).toContain('onfocusout={handleFocusOut}');
    });

    it('becomes a sheet with a backdrop and its own Close on a phone, where there is no hover', () => {
        expect(stripSource).toContain("const SHEET_QUERY = '(max-width: 639px)';");
        expect(stripSource).toContain('window.matchMedia(SHEET_QUERY).matches');
        expect(stripSource).toContain('data-frame-strip-backdrop');
        expect(stripSource).toContain("'inset-x-0 bottom-0 rounded-t-2xl motion-safe:slide-in-from-bottom-4'");
        expect(stripSource).toContain("aria-label={$_('common.close', { default: 'Close' })}");
    });

    it('opens the sheet by the tap itself, never by the hover or focus a touch browser replays first', () => {
        // A tap arrives as mouseenter, focus, click. Had the first opened the sheet, its backdrop
        // would sit under the finger when the click landed and close it again: a flicker.
        expect(stripSource).toContain("if (event.pointerType === 'touch' || isSheet()) return;");
        expect(stripSource).toContain("return target.matches(':focus-visible');");
        expect(stripSource).toContain('if (!isKeyboardFocus(event.target)) return;');
        // The click is what opens it on a phone.
        expect(stripSource).toContain('onclick={(event) => { event.stopPropagation(); show(index); }}');
        // With a backdrop, a Close and Escape, the pointer drifting off the strip is not a dismissal,
        // and a tap on the sheet's own picture (focus going nowhere) is not either.
        expect(stripSource).toContain('if (anchor?.sheet) return;\n        hide();');
        expect(stripSource).toContain('onmouseleave={() => { hoverPaused = false; hoverClose(); }}');
        expect(stripSource).not.toContain('onmouseleave={() => hide()}');
        // Only the sheet ignores focus going nowhere; a desktop pop-out still closes.
        expect(stripSource).toContain('if (!(next instanceof Node)) {\n            if (!anchor?.sheet) hide(true);');
    });

    it('returns focus to the thumbnail before closing, so Escape from the panel closes once', () => {
        expect(stripSource).toContain("if (index !== null) triggers[index]?.focus();\n            if (event.key === 'Escape') hide(true);");
        expect(stripSource).toContain('if (current !== null) triggers[current]?.focus(); hide(true); }}');
    });

    it('gives the other hover pop-outs the same tap rule', () => {
        for (const source of [popoutSource, filteredSource]) {
            expect(source).toContain("event.pointerType !== 'touch'");
            expect(source).toContain("target.matches(':focus-visible')");
        }
        for (const source of [previewSource, gardenPreviewSource, filteredSource]) {
            expect(source).not.toContain('onmouseenter={() => show(index)}');
            expect(source).not.toContain('onmouseenter={show}');
        }
        // Birds and Garden animals take the rule from the one shared controller.
        expect(previewSource).toContain('onpointerenter={(event) => popout.pointerEnter(event, index)}');
        expect(gardenPreviewSource).toContain('onpointerenter={(event) => popout.pointerEnter(event)}');
    });

    it('keeps bound trigger arrays reactive so Svelte does not warn for every thumbnail', () => {
        expect(stripSource).toContain('let triggers = $state<HTMLElement[]>([])');
        expect(popoutSource).toContain('triggers = $state<HTMLElement[]>([])');
        expect(previewSource).toContain('bind:this={popout.triggers[index]}');
    });

    it('labels what the model read in a frame as a read, with one action that names its effect', () => {
        expect(stripSource).toContain('detection.frame_model_read');
        expect(stripSource).toContain('detection.frame_read_note');
        expect(stripSource).toContain('detection.frame_use');
        expect(stripSource).toContain('onuse(moment)');
        // No second action: the whole scene belongs to the photograph, not to the pop-out.
        expect(stripSource).not.toContain('whole_scene');
    });

    it('marks the photograph in place rather than staging a preview', () => {
        expect(stripSource).toContain('aria-pressed={chosen}');
        // A check on the thumbnail's corner, not a word: "Chosen" broke mid-word in a 48px thumbnail.
        expect(stripSource).toContain('data-frame-strip-chosen');
        expect(stripSource).not.toContain('detection.frame_chosen_badge');
        expect(stripSource).not.toContain('wrap-anywhere text-media');
        expect(stripSource).toContain('detection.frame_is_photograph');
        expect(stripSource).not.toContain('Preview, not saved');
        expect(stripSource).not.toContain('snapshot_save');
    });

    it('keeps overflowing moments clickable beneath a non-interactive fade', () => {
        expect(stripSource).toContain('.snapshot-strip');
        expect(stripSource).toContain('scrollbar-width: none');
        expect(stripSource).toContain('moreBefore = node.scrollLeft > 1;');
        expect(stripSource).toContain('moreAfter = node.scrollLeft + node.clientWidth < node.scrollWidth - 1;');
        expect(stripSource).toContain("node.addEventListener('scroll', update, { passive: true })");
        expect(stripSource).toContain('data-snapshot-strip-fade');
        expect(stripSource).toContain('pointer-events-none');
        expect(stripSource).not.toContain('mask-image:');
        // The container keeps its size when the moment list changes, so a resize observer
        // alone would leave the ends describing a strip that is no longer there.
        expect(stripSource).toContain('new MutationObserver(update)');
        expect(stripSource).toContain('{ childList: true }');
    });

    it('gives a strip that runs on a control at each end, and the keyboard a way along it', () => {
        expect(stripSource).toContain('data-frame-strip-scroller');
        expect(stripSource).toContain('data-frame-strip-back');
        expect(stripSource).toContain('data-frame-strip-forward');
        expect(stripSource).toContain("$_('detection.frame_strip_scroll_left', { default: 'Scroll left' })");
        expect(stripSource).toContain("$_('detection.frame_strip_scroll_right', { default: 'Scroll right' })");
        // A hidden end control never catches a tap while it fades out.
        expect(stripSource).toContain("'pointer-events-none invisible opacity-0'");
        expect(stripSource).toContain("prefersReducedMotion() ? 'auto' : 'smooth'");
        for (const key of ["'ArrowLeft'", "'ArrowRight'", "'Home'", "'End'"]) {
            expect(stripSource).toContain(`key === ${key}`);
        }
        // Only keyboard focus moves the strip; moving it under a press would drop the click.
        expect(stripSource).toContain('if (isKeyboardFocus(target)) reveal(target, false);');
        // The photograph in use is brought into view when the strip opens.
        expect(stripSource).toContain('if (trigger) reveal(trigger, true);');
    });

    it('lifts the chosen moment like a dock item without using an active outline', () => {
        expect(stripSource).toContain("'z-10 -translate-y-1 scale-105 bg-on-media/15 opacity-100 shadow-lg shadow-media/50'");
        expect(stripSource).toContain('motion-reduce:translate-none motion-reduce:scale-none');
        expect(stripSource).not.toContain("? 'ring-2 ring-brand-400'");
    });

    it('degrades a missing thumbnail to a placeholder of the same size', () => {
        expect(stripSource).toContain("import MediaImage from './MediaImage.svelte'");
        expect(stripSource).toContain('class=\"block h-9 w-12 rounded-md bg-media-raised object-cover\"');
    });
});

describe('the record uses the strip and drops the framing toggle (#256)', () => {
    it('mounts the strip in the media footer (after the identification when the record stacks) and hands it the grouped moments', () => {
        const footerStart = modalSource.indexOf('data-detection-media-footer');
        expect(modalSource.indexOf('{#if !recordStacked && showInlineFramePicker}', footerStart)).toBeGreaterThan(footerStart);
        expect(modalSource.indexOf('{@render visitStrip()}', footerStart)).toBeGreaterThan(footerStart);
        const pickerStart = modalSource.indexOf('data-detection-inline-frame-picker', modalSource.indexOf('{#snippet visitStrip()}'));
        expect(pickerStart).toBeGreaterThan(-1);
        const picker = modalSource.slice(pickerStart, pickerStart + 1400);
        expect(picker).toContain('<FrameStrip');
        expect(picker).toContain('moments={frameMoments}');
        expect(picker).toContain('current={activeMoment}');
        expect(picker).toContain('onuse={(moment) => { void handleUseMoment(moment); }}');
        expect(modalSource).toContain('groupCandidatesIntoMoments(');
        expect(modalSource).toContain('asRecordedAvailable: originalFrigateSnapshotAvailable');
    });

    it('has no Best crop / Full frame switch; the photograph is the crop', () => {
        expect(modalSource).not.toContain('data-detection-media-toggle');
        expect(modalSource).not.toContain('detection.media_stored');
        expect(modalSource).not.toContain('detection.media_full_frame');
        expect(modalSource).not.toContain("mediaView = 'full'");
    });

    it('peeks at the whole scene on hover or focus and pins it on click', () => {
        expect(modalSource).toContain('data-detection-whole-scene-peek');
        // A pointer crossing the photograph on its way to Play or Close is not a request.
        expect(modalSource).toContain("import { WholeScenePeek } from '../utils/whole-scene-peek.svelte'");
        expect(modalSource).toContain('onmouseenter={wholeScene.enter}');
        expect(modalSource).toContain('onfocus={wholeScene.show}');
        expect(modalSource).toContain('onmouseleave={wholeScene.leave}');
        expect(modalSource).toContain('onblur={wholeScene.leave}');
        expect(modalSource).toContain('wholeScene.toggle()');
        expect(modalSource).toContain('aria-pressed={wholeScene.pinned}');
        // The peek only exists when the same moment has an uncropped frame to show, so never
        // over Frigate's own snapshot, whose "matching" frame would be another moment's.
        expect(modalSource).toContain('findMatchingFullFrameCandidate');
        expect(modalSource).toContain("currentSnapshotSource !== 'frigate_snapshot'\n        && wholeSceneSources.length > 0");
        expect(modalSource).toContain('{#if canPeekWholeScene}');
    });

    it('outlines every retained bird crop on the matching whole scene', () => {
        expect(modalSource).toContain('wholeScene.measure(sceneImageEl, wholeSceneCrops[0]?.crop_box, otherCropBoxes)');
        expect(modalSource).toContain('onload={wholeSceneLoaded}');
        expect(modalSource).toContain('data-detection-whole-scene-outline');
        expect(modalSource).toContain('data-detection-other-bird-outline');
        expect(reviewSource).toContain('data-review-other-bird-outline');
        expect(modalSource).toContain('{#if wholeSceneReady && wholeScene.outline}');
    });

    it('offers the whole-scene rescue only while pinned, and Escape unpins before it closes', () => {
        expect(modalSource).toContain('{#if canUseWholeScene}');
        expect(modalSource).toContain('detection.whole_scene_use');
        expect(modalSource).toContain('detection.whole_scene_back');
        expect(modalSource).toContain('useWholeSceneAsPhotograph()');
        expect(modalSource).toMatch(/if \(e\.key !== 'Escape'\) return;[\s\S]{0,200}?if \(wholeScene\.pinned\) \{[\s\S]{0,120}?resetMediaView\(\);[\s\S]{0,60}?return;/);
    });

    it('uses a frame straight from the pop-out, with no separate save step', () => {
        expect(modalSource).toContain('async function handleUseMoment(moment: FrameMoment)');
        expect(modalSource).toContain("await handleApplySnapshot('revert_original');");
        expect(modalSource).toContain("await handleApplySnapshot('candidate', candidate.candidate_id);");
        expect(modalSource).not.toContain('pendingSnapshotMode');
        expect(modalSource).not.toContain('handleSaveSnapshotSelection');
    });

    it('offers one decision and its alternative, and keeps every other action behind More actions', () => {
        const start = modalSource.indexOf('data-detection-identification-actions');
        expect(start).toBeGreaterThan(-1);
        const panel = modalSource.indexOf('data-detection-more-actions-panel', start);
        const row = modalSource.slice(start, panel);
        const confirm = row.indexOf('actions.confirm_species');
        expect(confirm).toBeGreaterThan(-1);
        expect(row.indexOf('actions.pick_species')).toBeGreaterThan(confirm);
        // One primary, one secondary: each takes its label's width, so a label wraps only when it is longer than the row.
        expect(row.match(/class="btn btn-primary /g)).toHaveLength(1);
        expect(row.match(/class="btn btn-secondary /g)).toHaveLength(1);
        expect(row).toContain('class="btn btn-primary min-h-11 w-full min-w-0 max-w-full px-4 text-sm sm:w-auto sm:flex-none"');
        expect(row).not.toContain('detection.score_again');
        const list = modalSource.slice(panel, modalSource.indexOf('</ul>', panel));
        const order = ['detection.score_again', 'detection.common_name_override_edit', 'data-detection-hide', 'actions.delete_detection'].map((marker) => list.indexOf(marker));
        expect(order.every((index) => index > -1)).toBe(true);
        expect([...order].sort((a, b) => a - b)).toEqual(order);
    });

    it('stacks its controls full width on a phone and lets the rail name the bird', () => {
        expect(modalSource).toContain('class="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-start" data-detection-identification-actions');
        // One action under the photograph, full width on a phone; the way back is on the photograph.
        expect(modalSource).toContain('class="btn btn-primary btn-focus-on-dark min-h-11 gap-2 px-4 text-sm max-sm:grow"');
        expect(modalSource).toContain('data-detection-whole-scene-back');
        // The rail's "Identified as" names the bird, and titles the dialog; the photograph never repeats it.
        expect(modalSource).not.toContain('data-detection-media-title');
        expect(modalSource).toContain('<h3 id="detection-modal-title" class="rounded-sm font-display text-2xl font-bold text-strong focus-ring" tabindex="-1" bind:this={nameElement}>{primaryName}</h3>');
    });
});

describe('removing a photo choice removes the thumbnail, not one framing of it (#1107)', () => {
    it('sends every candidate behind the choice and undoes only what the server removed', () => {
        expect(stripSource).toContain('const candidateIds = momentCandidateIds(moment);');
        expect(stripSource).toContain('const targets = await onremove(candidateIds, true);');
        expect(stripSource).toContain('removedPhoto = targets.length > 0 ? { eventId: subject, targets } : null;');
        expect(stripSource).toContain('previous.targets.map((target) => target.candidate_id),');
        expect(stripSource).toContain('Object.fromEntries(previous.targets.map((target) => [target.candidate_id, target.content_identity]))');
        expect(modalSource).toContain('const [candidateId, ...companionCandidateIds] = candidateIds;');
        expect(modalSource).toContain('return response.changed_dismissals ?? [];');
    });

    it('protects a choice when the server protects any of its framings, the original included (#1131)', () => {
        expect(stripSource).toContain('return photoChoiceRemovalBlockReason(moment, current, protectedChoiceIds);');
        expect(modalSource).toContain('protectedChoiceIds={protectedPhotoChoiceIds}');
        expect(modalSource).toContain('protectedPhotoChoiceIds = new Set(response.protected_photo_choice_ids ?? []);');
    });

    it('explains why removal is blocked separately for the active photo, protected original frame, and other protected choices (#1233)', () => {
        expect(stripSource).toContain("if (reason === 'current')");
        expect(stripSource).toContain("$_('visits.choose_first'");
        expect(stripSource).toContain("if (reason === 'as_recorded_protected')");
        expect(stripSource).toContain("$_('visits.original_photo_protected'");
        expect(stripSource).toContain("$_('visits.protected_photo_choice'");
        expect(stripSource).toContain('disabled={busy || blockReason !== null}');
        expect(stripSource).toContain('data-frame-strip-remove-reason={blockReason}');
    });

    it('keeps the strip, and its Undo, while the last removal can be undone even when no choice is left', () => {
        expect(modalSource).toContain('|| undoablePhotoRemoval === detection.frigate_event');
        expect(modalSource).toContain('undoablePhotoRemoval = dismissed ? eventId : null;');
        // The Undo row sits outside the strip, so an empty strip hides the frames and keeps it.
        const undoAt = stripSource.indexOf('{#if removedPhoto?.eventId === eventId}');
        expect(undoAt).toBeGreaterThan(stripSource.indexOf("data-snapshot-strip-shell"));
        expect(stripSource.slice(stripSource.indexOf('data-snapshot-strip-shell'), undoAt)).not.toContain('{#if noFrames}');
    });

    it('never lets a candidate read sent before a photo change replace that change\'s answer', () => {
        expect(modalSource).toContain('const listRevision = candidateListRevision;');
        expect(modalSource).toContain('const listIsFresh = () => listRevision === candidateListRevision;');
        expect(modalSource).toMatch(/if \(listIsFresh\(\)\) \{\s*snapshotCandidates = candidateList\.candidates \?\? \[\];/);
        expect(modalSource).toMatch(/candidateListRevision \+= 1;\s*snapshotCandidates = response\.candidates;/);
    });

    it('offers no Use as photograph for a whole scene the owner removed, and still lets it be looked at', () => {
        expect(modalSource).toContain('const canUseWholeScene = $derived(wholeScene.pinned && wholeSceneReady && !fullFrameSnapshotCandidate?.photo_hidden);');
        expect(modalSource).toContain('{#if canUseWholeScene}');
        // Back to the crop stays: the scene can still be inspected.
        expect(modalSource).toMatch(/\{#if wholeScene\.pinned && wholeSceneReady\}\s*<!-- The way back[\s\S]{0,800}?data-detection-whole-scene-back/);
    });
});
