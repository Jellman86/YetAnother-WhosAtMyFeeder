import type { ClassifierStatus } from '../api';

type CudaLibrary = NonNullable<ClassifierStatus['cuda_library']>;
type FailedInstall = NonNullable<CudaLibrary['legacy']['error']>;

// English fallbacks, for a locale still loading.
const FALLBACKS = {
    cuda_library_starting: 'This NVIDIA card needs an older GPU library (cuDNN, about 700 MB). The download is starting. Birds are identified on the CPU until it is in place.',
    cuda_library_downloading: 'Downloading the GPU library this NVIDIA card needs: {done} of {total} MB. Birds are identified on the CPU until it is in place.',
    cuda_library_installing: 'Installing the GPU library this NVIDIA card needs. Birds are identified on the CPU until it is in place.',
    cuda_library_ready: 'This NVIDIA card uses cuDNN {version}, the last release that supports it.',
    cuda_library_unsupported: 'This NVIDIA card is too old for the CUDA version in this image, so birds are identified on the CPU.',
    cuda_library_failed_not_enough_space: 'The GPU library this NVIDIA card needs was not downloaded: /data needs about 2.1 GB free. Free some space, then restart YA-WAMF. Birds are identified on the CPU meanwhile.',
    cuda_library_failed_download_failed: 'The GPU library this NVIDIA card needs could not be downloaded. Check that the server can reach files.pythonhosted.org, then restart YA-WAMF. Birds are identified on the CPU meanwhile.',
    cuda_library_failed_checksum_mismatch: 'The downloaded GPU library did not match its expected checksum, so it was discarded. Restart YA-WAMF to try again. Birds are identified on the CPU meanwhile.',
    cuda_library_failed_unpack_failed: 'The GPU library this NVIDIA card needs could not be unpacked. Check that /data is writable, then restart YA-WAMF. Birds are identified on the CPU meanwhile.',
    cuda_library_failed_unsupported_platform: 'No GPU library for this NVIDIA card is available on this platform, so birds are identified on the CPU.',
} as const;

type NoticeName = keyof typeof FALLBACKS;

export interface CudaLibraryNotice {
    tone: 'ok' | 'attention';
    key: string;
    fallback: string;
    values: Record<string, string | number>;
}

const MEGABYTE = 1024 * 1024;

function notice(tone: CudaLibraryNotice['tone'], name: NoticeName, values: CudaLibraryNotice['values'] = {}): CudaLibraryNotice {
    return { tone, key: `settings.detection.${name}`, fallback: FALLBACKS[name], values };
}

/**
 * What to say about the cuDNN an older NVIDIA card needs (#1242): fetched once, the CPU identifies
 * birds until it is in place, and a failure names its cause and what to do next.
 */
export function cudaLibraryNotice(library: CudaLibrary | null | undefined): CudaLibraryNotice | null {
    if (!library || library.choice === 'bundled') return null;
    if (library.choice === 'unsupported') return notice('attention', 'cuda_library_unsupported');
    const legacy = library.legacy;
    switch (legacy.state) {
        case 'ready':
            return notice('ok', 'cuda_library_ready', { version: legacy.version });
        case 'failed': {
            const error: FailedInstall = legacy.error ?? 'download_failed';
            return notice('attention', `cuda_library_failed_${error}`);
        }
        case 'installing':
            return notice('attention', 'cuda_library_installing');
        case 'missing':
            return notice('attention', 'cuda_library_starting');
        default:
            return notice('attention', 'cuda_library_downloading', {
                done: Math.floor((legacy.bytes_done ?? 0) / MEGABYTE),
                total: Math.round((legacy.bytes_total ?? 0) / MEGABYTE)
            });
    }
}
