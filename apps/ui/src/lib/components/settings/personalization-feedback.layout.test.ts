import { describe, expect, it, vi } from 'vitest';
import namingSource from './NamingSettings.svelte?raw';
import hardwareSource from './HardwareSettings.svelte?raw';
import dangerSource from './DangerZoneSettings.svelte?raw';
import settingsSource from '../../pages/Settings.svelte?raw';

describe('personalization feedback status and independent reset controls', () => {
    it('reports owner-taught and video-taught counts separately in Naming and Hardware settings', () => {
        expect(namingSource).toContain('data-personalization-sources');
        expect(namingSource).toContain('personalization_manual_feedback_rows');
        expect(namingSource).toContain('personalization_video_feedback_rows');
        expect(namingSource).toContain('personalization_video_feedback_weight');
        expect(namingSource).toContain('settings.detection.personalization_sources_summary');

        expect(hardwareSource).toContain('data-personalization-status');
        expect(hardwareSource).toContain('personalization_manual_feedback_rows');
        expect(hardwareSource).toContain('personalization_video_feedback_rows');
        expect(hardwareSource).toContain('settings.detection.personalization_owner_tags');
        expect(hardwareSource).toContain('settings.detection.personalization_video_tags');
    });

    it('offers independent destructive reset controls for video, owner, and all feedback with confirmation', () => {
        expect(dangerSource).toContain('data-danger-feedback-counts');
        expect(dangerSource).toContain('data-clear-feedback-source="video_consensus"');
        expect(dangerSource).toContain('data-clear-feedback-source="manual_tag"');
        expect(dangerSource).toContain('data-clear-feedback-source="all"');
        expect(dangerSource).toContain("onclick={() => handleClearFeedback('video_consensus')}");
        expect(dangerSource).toContain("onclick={() => handleClearFeedback('manual_tag')}");
        expect(dangerSource).toContain("onclick={() => handleClearFeedback('all')}");

        const start = settingsSource.indexOf('async function handleClearFeedback(');
        const end = settingsSource.indexOf('\n    async function ', start + 1);
        const body = settingsSource.slice(start, end);
        expect(body).toContain('settings.danger.clear_video_feedback_confirm');
        expect(body).toContain('settings.danger.clear_owner_feedback_confirm');
        expect(body).toContain('settings.danger.clear_feedback_confirm');
        expect(body).toContain('settings.danger.video_feedback_cleared');
        expect(body).toContain('settings.danger.owner_feedback_cleared');
        expect(body).toContain('settings.danger.feedback_cleared_count');
        expect(body).not.toContain('result.message');
        expect(body).toContain('await confirmAction(');
        expect(body).toContain('await clearClassificationFeedback(source)');
        expect(body).toContain('await loadClassifierStatus()');
    });

    it('sends the requested source query parameter when clearing feedback', async () => {
        const fetchMock = vi.fn().mockImplementation(async () =>
            new Response(JSON.stringify({ status: 'success', message: 'ok', deleted_count: 2, source: 'video_consensus' }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' }
            })
        );
        vi.stubGlobal('fetch', fetchMock);
        try {
            const { clearClassificationFeedback } = await import('../../api/maintenance');
            await clearClassificationFeedback('video_consensus');
            await clearClassificationFeedback('manual_tag');
            await clearClassificationFeedback('all');
            await clearClassificationFeedback();

            const urls = fetchMock.mock.calls.map(([url]) => String(url));
            expect(urls[0]).toMatch(/\/maintenance\/feedback\/clear\?source=video_consensus$/);
            expect(urls[1]).toMatch(/\/maintenance\/feedback\/clear\?source=manual_tag$/);
            expect(urls[2]).toMatch(/\/maintenance\/feedback\/clear$/);
            expect(urls[3]).toMatch(/\/maintenance\/feedback\/clear$/);
        } finally {
            vi.unstubAllGlobals();
        }
    });
});
