import { describe, expect, it } from 'vitest';
import { authoredLocale } from '../i18n/authored-locales';
import { PUBLISHED_LOCALES } from '../i18n/languages';
import { formatSnapshotFallbackReason, SNAPSHOT_FALLBACK_REASON_KEYS } from './snapshot-fallback-reason';

describe('formatSnapshotFallbackReason', () => {
    it('defines every known fallback reason and both HTTP templates in every published language', () => {
        for (const name of PUBLISHED_LOCALES) {
            const locale = authoredLocale(name) as {
                detection: { reclassification: { snapshot_fallback_reason: Record<string, string> } };
            };
            const map = locale.detection.reclassification.snapshot_fallback_reason;
            for (const key of [...SNAPSHOT_FALLBACK_REASON_KEYS, 'event_http', 'clip_http']) {
                expect(typeof map[key], `${name}: ${key}`).toBe('string');
                expect(map[key].trim().length, `${name}: ${key}`).toBeGreaterThan(0);
            }
            expect(map.event_http, `${name}: event_http`).toContain('{status}');
            expect(map.clip_http, `${name}: clip_http`).toContain('{status}');
        }
    });

    it('maps dynamic event_http_<status> and clip_http_<status> codes to localized templates', () => {
        const calls: Array<{ key: string; status?: string | number }> = [];
        const t = (key: string, options?: { default?: string; values?: Record<string, string | number> }) => {
            calls.push({ key, status: options?.values?.status });
            return `${key}:${options?.values?.status ?? ''}`;
        };

        expect(formatSnapshotFallbackReason('event_http_502', t)).toBe(
            'detection.reclassification.snapshot_fallback_reason.event_http:502'
        );
        expect(formatSnapshotFallbackReason('clip_http_404', t)).toBe(
            'detection.reclassification.snapshot_fallback_reason.clip_http:404'
        );
    });

    it('falls back to a localized generic message rather than leaking unknown snake_case codes', () => {
        const t = (key: string, options?: { default?: string }) =>
            key === 'detection.reclassification.snapshot_fallback_reason_generic'
                ? 'Localized generic fallback'
                : options?.default ?? key;

        expect(formatSnapshotFallbackReason('brand_new_backend_code', t)).toBe('Localized generic fallback');
        expect(formatSnapshotFallbackReason('', t)).toBe('Localized generic fallback');
        expect(formatSnapshotFallbackReason(null, t, 'Custom fallback')).toBe('Custom fallback');
    });

    it('recognizes settled automatic video reasons instead of falling back to clip unavailable', () => {
        const t = (key: string, options?: { default?: string }) =>
            key.startsWith('detection.reclassification.snapshot_fallback_reason.')
                ? `translated:${key}`
                : options?.default ?? key;

        expect(formatSnapshotFallbackReason('auto_video_off', t)).toBe(
            'translated:detection.reclassification.snapshot_fallback_reason.auto_video_off'
        );
        expect(formatSnapshotFallbackReason('auto_video_backlog_expired', t)).toBe(
            'translated:detection.reclassification.snapshot_fallback_reason.auto_video_backlog_expired'
        );
    });
});
