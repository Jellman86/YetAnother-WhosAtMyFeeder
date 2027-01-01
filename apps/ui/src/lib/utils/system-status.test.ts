import { describe, expect, it } from 'vitest';
import { alertsRow, audioRow, feedRow, healthAttention, healthPlaceName, openHealthItems, statusSummary, type StatusRow } from './system-status';
import { connectionProblems } from './connection-health';
import type { ServiceConnections } from '../api/diagnostics';
import type { LiveFeedState } from './live-feed-state';

const word = (row: StatusRow) => row.state.fallback;

describe('system status rows say each measured state in words', () => {
    it.each<[LiveFeedState, string, StatusRow['tone']]>([
        ['live', 'Live', 'ok'],
        ['connecting', 'Waiting for events', 'neutral'],
        ['broker_down', 'Not connected', 'attention'],
        ['frigate_down', 'Frigate not answering', 'attention'],
        ['app_only', 'Connected', 'neutral'],
        ['reconnecting', 'Reconnecting', 'neutral']
    ])('Frigate events while the feed is %s reads "%s" (%s)', (feed, expected, tone) => {
        const row = feedRow(feed);
        expect(word(row)).toBe(expected);
        expect(row.tone).toBe(tone);
    });

    it('is green only for a measured live feed, and amber only when a person must act', () => {
        const feeds: LiveFeedState[] = ['live', 'connecting', 'broker_down', 'frigate_down', 'app_only', 'reconnecting'];
        expect(feeds.filter((feed) => feedRow(feed).tone === 'ok')).toEqual(['live']);
        expect(feeds.filter((feed) => feedRow(feed).tone === 'attention')).toEqual(['broker_down', 'frigate_down']);
    });

    it('audio is Off by choice, and Listening only while the broker session is measured up', () => {
        expect(word(audioRow(false, 'live'))).toBe('Off');
        expect(audioRow(false, 'live').tone).toBe('neutral');
        expect(word(audioRow(true, 'live'))).toBe('Listening');
        expect(audioRow(true, 'live').tone).toBe('ok');
        // Frigate's API being down does not stop audio detections arriving through the broker.
        expect(word(audioRow(true, 'frigate_down'))).toBe('Listening');
    });

    it('audio that hears calls no camera is linked to says so, without asking for attention', () => {
        for (const feed of ['live', 'frigate_down'] as const) {
            expect(word(audioRow(true, feed, true))).toBe('No camera linked');
            expect(audioRow(true, feed, true).tone).toBe('neutral');
        }
        // The links only matter while calls can arrive.
        expect(word(audioRow(true, 'broker_down', true))).toBe('Not listening');
        expect(word(audioRow(false, 'live', true))).toBe('Off');
        expect(openHealthItems(null, { subsystems: [{ key: 'audio', state: 'ok', cause: 'hearing_unlinked' }] })).toBe(0);
    });

    it('audio never claims to listen without a measured broker session', () => {
        for (const feed of ['connecting', 'broker_down', 'reconnecting'] as const) {
            expect(word(audioRow(true, feed))).toBe('Not listening');
            // The Frigate events row already asks for the action; one cause is not flagged twice.
            expect(audioRow(true, feed).tone).toBe('neutral');
        }
        expect(word(audioRow(true, 'app_only'))).toBe('On');
        expect(audioRow(true, 'app_only').tone).toBe('neutral');
    });

    it('alerts are On or Off, and left out when they were not read', () => {
        expect(word(alertsRow(true)!)).toBe('On');
        expect(alertsRow(true)!.tone).toBe('ok');
        expect(word(alertsRow(false)!)).toBe('Off');
        expect(alertsRow(false)!.tone).toBe('neutral');
        expect(alertsRow(null)).toBeNull();
    });

    it('every row carries a label, a state and a sentence for its tooltip', () => {
        for (const row of [feedRow('live'), audioRow(true, 'live'), alertsRow(false)!]) {
            expect(row.label.key).toMatch(/^status\.row_/);
            expect(row.state.key).toMatch(/^status\.state_/);
            expect(row.detail.fallback.length).toBeGreaterThan(row.state.fallback.length);
        }
    });
});

describe('the Health link counts open issues only', () => {
    it('asks for attention with the number of open issues', () => {
        expect(healthAttention(2)).toEqual({ needsAttention: true, count: 2 });
        expect(healthAttention(1)).toEqual({ needsAttention: true, count: 1 });
    });

    it('is plain when nothing is open or nothing was read', () => {
        expect(healthAttention(0)).toEqual({ needsAttention: false, count: 0 });
        expect(healthAttention(null)).toEqual({ needsAttention: false, count: 0 });
        expect(healthAttention(Number.NaN)).toEqual({ needsAttention: false, count: 0 });
        expect(healthAttention(-3)).toEqual({ needsAttention: false, count: 0 });
    });
});

describe('the count is what is measured wrong now, never recorded history', () => {
    const down = {
        mqtt: { state: 'disconnected', server: 'mqtt.invalid', port: 1883 },
        frigate: { state: 'unreachable', url: 'http://frigate.invalid:5000', availability: 'unknown' },
        generated_at: '2026-11-15T12:00:00Z'
    } as ServiceConnections;
    const verdict = (key: string, state: string, cause: string) => ({ key, state, cause });

    it('counts the failed connections once, not again as their own verdicts', () => {
        expect(openHealthItems(null, null)).toBe(0);
        expect(connectionProblems(down).length).toBe(2);
        const status = { subsystems: [verdict('mqtt', 'error', 'disconnected'), verdict('frigate', 'error', 'unreachable')] };
        expect(openHealthItems(down, status)).toBe(2);
    });

    it('counts a missing identification model once, and nothing that was not measured', () => {
        expect(openHealthItems(null, { subsystems: [verdict('classifier', 'error', 'model_missing')] })).toBe(1);
        // Optional parts without a measured state, and parts unmeasured or off, are not issues.
        expect(openHealthItems(null, { subsystems: [{ key: 'finder', cause: 'not_downloaded' }] })).toBe(0);
        expect(openHealthItems(null, { subsystems: [verdict('audio', 'unknown', 'nothing_heard'), verdict('finder', 'off', 'none_selected')] })).toBe(0);
    });

    it('adds every other part the live status measured as failing or degraded', () => {
        const status = {
            subsystems: [
                verdict('mqtt', 'ok', 'connected'),
                verdict('finder', 'degraded', 'cpu_fallback'),
                verdict('storage', 'error', 'not_writable'),
                verdict('frigate', 'degraded', 'cameras_offline')
            ]
        };
        expect(openHealthItems(null, status)).toBe(3);
    });

    it('clears as soon as the measurement recovers', () => {
        expect(openHealthItems(null, { subsystems: [verdict('finder', 'degraded', 'cpu_fallback')] })).toBe(1);
        expect(openHealthItems(null, { subsystems: [verdict('finder', 'ok', 'ready')] })).toBe(0);
    });
});

describe('the one-line status summary says the most important measured state', () => {
    const rows = (feed: LiveFeedState, alerts: boolean | null = true): StatusRow[] =>
        [feedRow(feed), audioRow(true, feed), alertsRow(alerts)].filter((row): row is StatusRow => row !== null);
    const said = (summary: ReturnType<typeof statusSummary>): string =>
        summary.kind === 'issues' ? `issues ${summary.count}` : `${summary.row.label.fallback}: ${summary.row.state.fallback}`;

    it('leads with the open issues the Health link counts, for the owner', () => {
        expect(said(statusSummary(feedRow('live'), rows('live'), healthAttention(2)))).toBe('issues 2');
    });

    it('with nothing open and every row working, names the measured live feed, not a blanket "all fine"', () => {
        expect(said(statusSummary(feedRow('live'), rows('live'), healthAttention(0)))).toBe('Frigate events: Live');
    });

    it('says a feed that is reconnecting, or not yet measured, in words', () => {
        expect(said(statusSummary(feedRow('reconnecting'), rows('reconnecting'), healthAttention(0)))).toBe('Frigate events: Reconnecting');
        expect(said(statusSummary(feedRow('connecting'), rows('connecting'), healthAttention(0)))).toBe('Frigate events: Waiting for events');
    });

    it('puts a row that needs a person ahead of the feed', () => {
        const alertsNeedAPerson: StatusRow = { ...alertsRow(true) as StatusRow, tone: 'attention' };
        expect(statusSummary(feedRow('live'), [feedRow('live'), alertsNeedAPerson], healthAttention(0))).toEqual({ kind: 'row', row: alertsNeedAPerson });
        expect(said(statusSummary(feedRow('broker_down'), rows('broker_down'), healthAttention(0)))).toBe('Frigate events: Not connected');
    });

    it('gives a guest, who has no Health count, the feed as the page measures it', () => {
        expect(said(statusSummary(feedRow('app_only'), rows('app_only', null), null))).toBe('Frigate events: Connected');
    });
});

describe('the Health place carries the status where the sidebar has no room for it', () => {
    it('is named by the open issues as the status link is, "Health" said first', () => {
        expect(healthPlaceName('Health', '2 issues need attention')).toBe('Health: 2 issues need attention');
    });

    it('is just its own name with nothing open, or while the status shows itself', () => {
        expect(healthPlaceName('Health', null)).toBe('Health');
    });
});
