import { beforeAll, describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import { addMessages, init } from 'svelte-i18n';
import RecordVideoStatusNotice from './RecordVideoStatusNotice.svelte';
import modalSource from '../DetectionModal.svelte?raw';
import enDetection from '../../i18n/locales/en/detection.json';
import type { Detection } from '../../api';
import type { VideoFailureInsight } from '../../utils/frigate-errors';

const detection = {
    frigate_event: 'evt-settled-1',
    display_name: 'Robin',
    category_name: 'robin',
    score: 0.62,
    detection_time: '2026-12-04T09:00:00Z',
    camera_name: 'FeederCam',
    manual_tagged: false,
    video_classification_status: null,
    video_classification_error: 'auto_video_off'
} as Detection;

const emptyInsight: VideoFailureInsight = {
    errorCode: 'auto_video_off',
    summary: '',
    causes: [],
    checks: [],
    isFrigateRelated: false
};

beforeAll(() => {
    addMessages('en', { detection: enDetection });
    init({ fallbackLocale: 'en', initialLocale: 'en' });
});

describe('RecordVideoStatusNotice settled automatic video note', () => {
    it('renders a calm neutral note without error details and with an optional quiet action button', () => {
        const html = render(RecordVideoStatusNotice, {
            props: {
                detection,
                tone: 'neutral',
                title: 'Video not analysed automatically',
                description: 'Automatic video analysis was turned off when this visit arrived, so the snapshot identification was kept.',
                insight: emptyInsight,
                upstreamMissing: false,
                showTechnicalDetails: false,
                docsUrl: 'https://example.invalid/docs',
                actionLabel: 'Analyse video',
                onaction: () => {}
            }
        }).body;

        expect(html).toContain('data-video-status-notice="neutral"');
        expect(html).toContain('Video not analysed automatically');
        expect(html).toContain('data-video-status-action');
        expect(html).toContain('Analyse video');
        expect(html).not.toContain('<details');
    });

    it('omits the action button when no action handler or label is passed', () => {
        const html = render(RecordVideoStatusNotice, {
            props: {
                detection,
                tone: 'neutral',
                title: 'Video not analysed automatically',
                description: 'Automatic video analysis was turned off when this visit arrived, so the snapshot identification was kept.',
                insight: emptyInsight,
                upstreamMissing: false,
                showTechnicalDetails: false,
                docsUrl: 'https://example.invalid/docs'
            }
        }).body;

        expect(html).not.toContain('data-video-status-action');
    });

    it('wires settled automatic video jobs calmly in DetectionModal without technical error disclosure', () => {
        expect(modalSource).toContain('hasOwnerDetectionActions && isVideoAnalysisSettledAuto(detection)');
        expect(modalSource).toContain("if (videoAnalysisSettledAuto) return 'neutral';");
        expect(modalSource).toContain('showTechnicalDetails={videoStatusShowTechnicalDetails && !videoAnalysisSettledAuto}');
        expect(modalSource).toContain('&& Boolean(detection.has_clip || fullVisitFetched)');
        expect(modalSource).toContain('return frigateNotice ? `${settledCopy} ${frigateNotice}` : settledCopy;');
        expect(modalSource).toContain("detection.video_analysis.settled_auto_title");
        expect(modalSource).toContain("detection.video_analysis.settled_auto_off");
        expect(modalSource).toContain("detection.video_analysis.settled_auto_backlog_expired");
        expect(modalSource).toContain("detection.video_analysis.analyse_video_action");
    });
});
