import { beforeAll, describe, expect, it } from 'vitest';
// @ts-expect-error -- vitest runs in node; the app itself has no node types.
import { readdirSync, readFileSync } from 'node:fs';
import { get } from 'svelte/store';
import { _, addMessages, init, locale } from 'svelte-i18n';
import { authoredLocale } from '../i18n/authored-locales';
import { DRAFT_LOCALES, PUBLISHED_LOCALES, type SupportedLocale } from '../i18n/languages';
import type { JobProgressItem } from '../stores/job_progress.svelte';
import { buildGlobalProgressSummary, type JobsTranslateFn } from './presenter';

/**
 * The progress line in every language, from the real locale files and through the app's own
 * formatter (#1320): the server's unit token never reaches the sentence, and the noun agrees with
 * the number before it. "2 из 5 frames" was what a Russian reader saw.
 */

/** As `GlobalProgress.svelte` translates. */
const t: JobsTranslateFn = (key, values, fallback) => get(_)(key, { values, default: fallback });

function progressLine(language: SupportedLocale, job: Partial<JobProgressItem>): string | null {
    void locale.set(language);
    const item: JobProgressItem = {
        id: 'job', kind: 'video_analysis', title: 'Job', status: 'running', current: 1, total: 1,
        startedAt: 1, updatedAt: 1, source: 'system', ...job
    };
    return buildGlobalProgressSummary([item], new Map(), null, 2, t, (kind) => kind).progressLabel;
}

/** The line drawn from the server's own total, which carries the token without a job. */
function serverProgressLine(language: SupportedLocale, unit: string, current: number, total: number): string | null {
    void locale.set(language);
    const item: JobProgressItem = {
        id: 'video:a', kind: 'video_analysis', title: 'Job', status: 'running', current, total, unit,
        startedAt: 1, updatedAt: 1, source: 'system'
    };
    return buildGlobalProgressSummary([item], new Map(), null, 2, t, (kind) => kind, {
        running: 1, queued: 0, progress: { current, total, unit }, browserOnly: []
    }).progressLabel;
}

type Published = (typeof PUBLISHED_LOCALES)[number];
const TOTALS = [1, 2, 5, 21] as const;

/** One finished out of 1, 2, 5 and 21. */
const FRAMES: Record<Published, string[]> = {
    en: ['1 of 1 frame', '1 of 2 frames', '1 of 5 frames', '1 of 21 frames'],
    es: ['1 de 1 fotograma', '1 de 2 fotogramas', '1 de 5 fotogramas', '1 de 21 fotogramas'],
    fr: ['1 sur 1 image', '1 sur 2 images', '1 sur 5 images', '1 sur 21 images'],
    de: ['1 von 1 Bild', '1 von 2 Bildern', '1 von 5 Bildern', '1 von 21 Bildern'],
    ja: ['1 フレーム中 1 フレーム', '2 フレーム中 1 フレーム', '5 フレーム中 1 フレーム', '21 フレーム中 1 フレーム'],
    zh: ['共 1 帧，已处理 1 帧', '共 2 帧，已处理 1 帧', '共 5 帧，已处理 1 帧', '共 21 帧，已处理 1 帧'],
    ru: ['1 из 1 кадра', '1 из 2 кадров', '1 из 5 кадров', '1 из 21 кадра'],
    pt: ['1 de 1 quadro', '1 de 2 quadros', '1 de 5 quadros', '1 de 21 quadros'],
    it: ['1 di 1 fotogramma', '1 di 2 fotogrammi', '1 di 5 fotogrammi', '1 di 21 fotogrammi']
};

/** "Detection" is the database row; to the owner it is a capture (docs/standards/glossary.md). */
const DETECTIONS: Record<Published, string[]> = {
    en: ['1 of 1 capture checked', '1 of 2 captures checked', '1 of 5 captures checked', '1 of 21 captures checked'],
    es: ['1 de 1 captura comprobada', '1 de 2 capturas comprobadas', '1 de 5 capturas comprobadas', '1 de 21 capturas comprobadas'],
    fr: ['1 sur 1 capture vérifiée', '1 sur 2 captures vérifiées', '1 sur 5 captures vérifiées', '1 sur 21 captures vérifiées'],
    de: ['1 von 1 Aufnahme geprüft', '1 von 2 Aufnahmen geprüft', '1 von 5 Aufnahmen geprüft', '1 von 21 Aufnahmen geprüft'],
    ja: ['撮影 1 件中 1 件を確認', '撮影 2 件中 1 件を確認', '撮影 5 件中 1 件を確認', '撮影 21 件中 1 件を確認'],
    zh: ['共 1 次拍摄，已检查 1 次', '共 2 次拍摄，已检查 1 次', '共 5 次拍摄，已检查 1 次', '共 21 次拍摄，已检查 1 次'],
    ru: ['Проверено 1 из 1 снимка', 'Проверено 1 из 2 снимков', 'Проверено 1 из 5 снимков', 'Проверено 1 из 21 снимка'],
    pt: ['1 de 1 captura verificada', '1 de 2 capturas verificadas', '1 de 5 capturas verificadas', '1 de 21 capturas verificadas'],
    it: ['1 di 1 acquisizione controllata', '1 di 2 acquisizioni controllate', '1 di 5 acquisizioni controllate', '1 di 21 acquisizioni controllate']
};

/** "items" is the server's word for "no unit given", so the sentence has no noun to get wrong. */
const ITEMS: Record<Published, string[]> = {
    en: ['1 of 1 done', '1 of 2 done', '1 of 5 done', '1 of 21 done'],
    es: ['1 de 1 completados', '1 de 2 completados', '1 de 5 completados', '1 de 21 completados'],
    fr: ['1 sur 1 terminés', '1 sur 2 terminés', '1 sur 5 terminés', '1 sur 21 terminés'],
    de: ['1 von 1 erledigt', '1 von 2 erledigt', '1 von 5 erledigt', '1 von 21 erledigt'],
    ja: ['1 件中 1 件完了', '2 件中 1 件完了', '5 件中 1 件完了', '21 件中 1 件完了'],
    zh: ['已完成 1/1', '已完成 1/2', '已完成 1/5', '已完成 1/21'],
    ru: ['Готово: 1 из 1', 'Готово: 1 из 2', 'Готово: 1 из 5', 'Готово: 1 из 21'],
    pt: ['1 de 1 concluídos', '1 de 2 concluídos', '1 de 5 concluídos', '1 de 21 concluídos'],
    it: ['1 di 1 completati', '1 di 2 completati', '1 di 5 completati', '1 di 21 completati']
};

const BY_TOKEN: Record<string, Record<Published, string[]>> = { frames: FRAMES, detections: DETECTIONS, items: ITEMS };

/** The sign's place and spacing are the language's own, so the share is written by the platform. */
const DOWNLOAD: Record<Published, (share: string) => string> = {
    en: (share) => `${share} downloaded`,
    es: (share) => `${share} descargado`,
    fr: (share) => `${share} téléchargé`,
    de: (share) => `${share} heruntergeladen`,
    ja: (share) => `${share} ダウンロード済み`,
    zh: (share) => `已下载 ${share}`,
    ru: (share) => `Загружено ${share}`,
    pt: (share) => `${share} baixado`,
    it: (share) => `${share} scaricato`
};

beforeAll(() => {
    for (const language of [...PUBLISHED_LOCALES, ...DRAFT_LOCALES]) addMessages(language, authoredLocale(language));
    void init({ fallbackLocale: 'en', initialLocale: 'en' });
});

describe('the unit of the job progress line', () => {
    for (const language of PUBLISHED_LOCALES) {
        for (const [token, expected] of Object.entries(BY_TOKEN)) {
            it(`says "${token}" in ${language}, agreeing with 1, 2, 5 and 21`, () => {
                expect(TOTALS.map((total) => progressLine(language, { unit: token, total }))).toEqual(expected[language]);
                expect(TOTALS.map((total) => serverProgressLine(language, token, 1, total))).toEqual(expected[language]);
            });
        }

        it(`leaves out a unit it does not know in ${language}`, () => {
            for (const unknown of ['widgets', 'constructor']) {
                expect(TOTALS.map((total) => progressLine(language, { unit: unknown, total }))).toEqual(ITEMS[language]);
                expect(TOTALS.map((total) => serverProgressLine(language, unknown, 1, total))).toEqual(ITEMS[language]);
            }
        });

        it(`says how much of a model is downloaded in ${language}`, () => {
            expect(progressLine(language, { kind: 'model_download', current: 42, total: 100 })).toBe(
                DOWNLOAD[language](new Intl.NumberFormat(language, { style: 'percent' }).format(0.42))
            );
        });

        it(`writes the numbers as ${language} writes them, also after another language was shown`, () => {
            const written = new Intl.NumberFormat(language);
            for (const token of [...Object.keys(BY_TOKEN), 'widgets']) {
                const line = progressLine(language, { unit: token, current: 1234, total: 12345 });
                expect(line, token).toContain(written.format(1234));
                expect(line, token).toContain(written.format(12345));
            }
        });
    }

    it('gives a draft language the English sentence, never the token, where it has none of its own', () => {
        for (const language of DRAFT_LOCALES) {
            expect(progressLine(language, { unit: 'detections', total: 5 })).toBe('1 of 5 captures checked');
        }
    });

    it('words every job this browser creates without a unit by what the job counts', () => {
        const byKind: Record<string, Record<Published, string[]>> = {
            reclassify: FRAMES,
            reclassify_batch: DETECTIONS,
            backfill: DETECTIONS,
            weather_backfill: DETECTIONS,
            taxonomy_sync: ITEMS,
            a_later_kind: ITEMS
        };
        for (const language of PUBLISHED_LOCALES) {
            for (const [kind, expected] of Object.entries(byKind)) {
                expect(progressLine(language, { kind, total: 21 }), `${language} ${kind}`).toBe(expected[language][3]);
            }
        }
    });

    it('knows every unit the server sends', () => {
        const services = new URL('../../../../../backend/app/services/', import.meta.url);
        const model = readFileSync(new URL('../models/jobs.py', services), 'utf8') as string;
        const sent = new Set<string>([...model.matchAll(/^ {4}unit: str = "(\w+)"/gm)].map((match) => match[1]));
        for (const file of readdirSync(services) as string[]) {
            if (!file.endsWith('.py')) continue;
            const source = readFileSync(new URL(file, services), 'utf8') as string;
            for (const match of source.matchAll(/"unit": "(\w+)"/g)) sent.add(match[1]);
        }
        expect([...sent].sort(), 'a new unit needs its sentence in presenter.ts and every locale').toEqual(Object.keys(BY_TOKEN).sort());
    });
});
