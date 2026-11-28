import { describe, expect, it } from 'vitest';

import connectionSource from './ConnectionSettings.svelte?raw';
import camerasSectionSource from './sections/CamerasSection.svelte?raw';
import settingsPageSource from '../../pages/Settings.svelte?raw';

// The MQTT topic an automation records feeder refills on (#946): off until the owner names one.
describe('the refill topic setting', () => {
    it('sits under Cameras & connection, More options, after the Frigate details', () => {
        const more = connectionSource.indexOf('{#if showMore}');
        const frigateMore = connectionSource.indexOf('id="settings-group-frigate-more"');
        const refill = connectionSource.indexOf('id="settings-group-refill-topic"');
        const mqttBroker = connectionSource.indexOf('id="settings-group-connection-mqtt-section"');
        expect(more).toBeGreaterThan(-1);
        expect(refill).toBeGreaterThan(frigateMore);
        // Before the main region opens again, so it is drawn only under More options.
        expect(refill).toBeLessThan(mqttBroker);
        expect(camerasSectionSource).toContain('bind:refillTopic');
    });

    it('is one labelled text field, saved trimmed with the rest of the page and empty by default', () => {
        expect(connectionSource).toContain('field="refill_topic"');
        expect(connectionSource).toContain('labelId="setting-refill-topic"');
        expect(settingsPageSource).toContain("let refillTopic = $state('');");
        expect(settingsPageSource).toContain("{ field: 'refill_topic', draft: refillTopic, saved: s.refill_topic ?? '' }");
        expect(settingsPageSource).toContain('refill_topic: refillTopic.trim(),');
    });
});
