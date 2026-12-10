import { describe, expect, it } from 'vitest';
import type { ClassifierStatus } from '../api';
import { cudaLibraryNotice } from './cuda-library';

type CudaLibrary = NonNullable<ClassifierStatus['cuda_library']>;

const library = (overrides: Partial<Omit<CudaLibrary, 'legacy'>> & { legacy?: Partial<CudaLibrary['legacy']> }): CudaLibrary => ({
    choice: 'legacy',
    unavailable_reason: 'legacy_cudnn_missing',
    ...overrides,
    legacy: { version: '9.10.2.21', state: 'missing', bytes_done: 0, bytes_total: 0, error: null, ...overrides.legacy }
});

describe('the GPU library an older NVIDIA card needs (#1242)', () => {
    it('says nothing for a card the bundled library serves', () => {
        expect(cudaLibraryNotice(null)).toBeNull();
        expect(cudaLibraryNotice(library({ choice: 'bundled', unavailable_reason: null }))).toBeNull();
    });

    it('shows download progress in megabytes and that the CPU is used meanwhile', () => {
        const notice = cudaLibraryNotice(library({ legacy: { state: 'downloading', bytes_done: 52_428_800, bytes_total: 706_758_467 } }));
        expect(notice).toMatchObject({ tone: 'attention', key: 'settings.detection.cuda_library_downloading', values: { done: 50, total: 674 } });
        expect(notice?.fallback).toContain('{done} of {total}\u00a0MB');
    });

    it('says the download is starting before any of it has arrived', () => {
        expect(cudaLibraryNotice(library({}))).toMatchObject({ tone: 'attention', key: 'settings.detection.cuda_library_starting', values: {} });
    });

    it('says when the library is in use', () => {
        expect(cudaLibraryNotice(library({ unavailable_reason: null, legacy: { state: 'ready' } }))).toMatchObject({
            tone: 'ok',
            key: 'settings.detection.cuda_library_ready',
            values: { version: '9.10.2.21' }
        });
    });

    it('names the cause and the next step when the download fails', () => {
        for (const error of ['not_enough_space', 'download_failed', 'checksum_mismatch', 'unpack_failed', 'unsupported_platform'] as const) {
            expect(cudaLibraryNotice(library({ legacy: { state: 'failed', error } }))).toMatchObject({
                tone: 'attention',
                key: `settings.detection.cuda_library_failed_${error}`,
                values: {}
            });
        }
    });

    it('says plainly when no library can serve the card', () => {
        expect(cudaLibraryNotice(library({ choice: 'unsupported', unavailable_reason: 'card_unsupported' }))).toMatchObject({
            tone: 'attention',
            key: 'settings.detection.cuda_library_unsupported',
            values: {}
        });
    });
});
