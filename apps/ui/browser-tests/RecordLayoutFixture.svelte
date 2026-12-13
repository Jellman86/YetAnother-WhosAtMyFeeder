<script lang="ts">
    import DetectionModal from '../src/lib/components/DetectionModal.svelte';
    import { authStore } from '../src/lib/stores/auth.svelte';
    import { settingsStore } from '../src/lib/stores/settings.svelte';
    import type { Detection, Settings } from '../src/lib/api';

    // Prop and auth boundary fixture for the record's layout. The real dialog draws everything; the
    // spec answers its requests. `?record=short` is a record with no clip, no reference and no
    // lineage; the default is a long one with all of them. `?guest=true` opens it as a visitor. `?readings=` gives the long record
    // a snapshot reading that named another bird than its video reading.
    const query = new URLSearchParams(window.location.search);
    const short = query.get('record') === 'short';
    const readings = query.get('readings');
    const secondaryModel = query.get('secondaryModel');
    const activeModelParam = query.get('activeModel');
    const detectionModel = query.get('detectionModel');
    authStore.statusLoaded = true;
    authStore.statusHealthy = true;
    authStore.authRequired = true;
    authStore.publicAccessEnabled = true;
    authStore.isAuthenticated = query.get('guest') !== 'true';
    authStore.enrichmentSummarySource = short ? 'disabled' : 'wikipedia';
    authStore.enrichmentSightingsSource = short ? 'disabled' : 'ebird';
    authStore.ebirdEnabled = !short;
    if (secondaryModel) {
        const activeModelId = activeModelParam === 'unset' ? undefined : (activeModelParam ?? 'small_birds');
        settingsStore.settings = {
            ...(settingsStore.settings ?? {}),
            display_common_names: true,
            scientific_name_primary: false,
            ...(activeModelId !== undefined ? { active_model_id: activeModelId } : {}),
            secondary_model_id: secondaryModel
        } as Settings;
    }

    const detection: Detection = $state(short
        ? {
            frigate_event: 'record-layout-short',
            display_name: 'Robin',
            camera_name: 'feeder',
            detection_time: '2026-11-19T09:12:00Z',
            score: 0.74
        }
        : {
            frigate_event: 'record-layout-long',
            display_name: 'Eurasian Magpie',
            common_name: 'Eurasian Magpie',
            scientific_name: 'Pica pica',
            camera_name: 'greenhousecam',
            detection_time: '2026-11-19T15:31:00Z',
            score: 0.99,
            frigate_score: 0.71,
            has_clip: true,
            video_classification_status: 'completed',
            video_classification_label: 'Eurasian Magpie',
            video_classification_score: 0.99,
            ...(detectionModel ? { model_id: detectionModel } : {})
        });
    if (!short && (readings === 'renamed' || readings === 'decided' || readings === 'rerun')) {
        Object.assign(detection, {
            score: 0.92,
            // decided: the owner chose the species; rerun: the owner only asked the model again.
            manual_tagged: readings === 'decided' || readings === 'rerun',
            classification_input: readings === 'decided' ? { source: 'owner_species_choice' } : { source: 'model_crop', is_cropped: true },
            video_classification_label: 'Pica pica',
            video_classification_score: 0.92,
            video_classification_input_source: 'model_crop',
            reading_agreement: 'disagree',
            snapshot_reading: { label: 'Corvus corone', scientific_name: 'Corvus corone', common_name: 'Carrion Crow', score: 0.81 },
            video_reading: { label: 'Pica pica', scientific_name: 'Pica pica', common_name: 'Eurasian Magpie', score: 0.92 }
        });
    } else if (!short && readings === 'kept') {
        Object.assign(detection, {
            display_name: 'Common Wood-Pigeon',
            common_name: 'Common Wood-Pigeon',
            scientific_name: 'Columba palumbus',
            category_name: 'Columba palumbus',
            video_classification_label: 'Pica pica',
            video_classification_score: 0.67,
            video_classification_input_source: 'model_crop',
            reading_agreement: 'disagree',
            snapshot_reading: { label: 'Columba palumbus', scientific_name: 'Columba palumbus', common_name: 'Common Wood-Pigeon', score: 0.99 },
            video_reading: { label: 'Pica pica', scientific_name: 'Pica pica', common_name: 'Eurasian Magpie', score: 0.67 }
        });
    }
</script>

<DetectionModal
    {detection}
    llmReady={false}
    onPlayVideo={short ? undefined : () => {}}
    onReclassify={readings ? () => {} : undefined}
    onClose={() => {}}
    onViewSpecies={() => {}}
/>
