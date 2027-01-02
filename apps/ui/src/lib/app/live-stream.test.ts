import { afterEach, describe, expect, it, vi } from 'vitest';

import { createLiveStream } from './live-stream';

class FakeEventSource {
    static instances: FakeEventSource[] = [];
    readonly url: string;
    readyState = 0;
    onopen: ((event: Event) => void) | null = null;
    onmessage: ((event: MessageEvent<string>) => void) | null = null;
    onerror: ((event: Event) => void) | null = null;
    closed = false;

    constructor(url: string) {
        this.url = url;
        FakeEventSource.instances.push(this);
    }

    close(): void {
        this.closed = true;
        this.readyState = 2;
    }

    emitOpen(): void {
        this.readyState = 1;
        this.onopen?.(new Event('open'));
    }

    emitMessage(data: string): void {
        this.onmessage?.({ data } as MessageEvent<string>);
    }

    emitError(): void {
        this.onerror?.(new Event('error'));
    }
}

afterEach(() => {
    FakeEventSource.instances = [];
});

function openStream() {
    return createLiveStream({
        createSource: (url) => new FakeEventSource(url) as unknown as EventSource
    });
}

describe('createLiveStream', () => {
    it('opens at most one EventSource for overlapping connects', async () => {
        const stream = openStream();
        let releaseFirst: (url: string) => void = () => undefined;
        const firstUrl = new Promise<string>((resolve) => {
            releaseFirst = resolve;
        });

        const first = stream.connect(() => firstUrl, {
            onOpen: vi.fn(),
            onMessage: vi.fn(),
            onError: vi.fn()
        });
        const second = stream.connect(async () => '/api/sse?ticket=second', {
            onOpen: vi.fn(),
            onMessage: vi.fn(),
            onError: vi.fn()
        });

        releaseFirst('/api/sse?ticket=first');
        await Promise.all([first, second]);

        const open = FakeEventSource.instances.filter((source) => !source.closed);
        expect(FakeEventSource.instances).toHaveLength(1);
        expect(open).toHaveLength(1);
        expect(open[0]?.url).toBe('/api/sse?ticket=second');
        expect(stream.openCount).toBe(1);
    });

    it('closes the previous stream before opening the next', async () => {
        const stream = openStream();
        await stream.connect(async () => '/api/sse?ticket=one', {
            onOpen: vi.fn(),
            onMessage: vi.fn(),
            onError: vi.fn()
        });
        await stream.connect(async () => '/api/sse?ticket=two', {
            onOpen: vi.fn(),
            onMessage: vi.fn(),
            onError: vi.fn()
        });

        expect(FakeEventSource.instances).toHaveLength(2);
        expect(FakeEventSource.instances[0]?.closed).toBe(true);
        expect(FakeEventSource.instances[1]?.closed).toBe(false);
        expect(stream.openCount).toBe(1);
    });

    it('does not open a stream after close during the URL lookup', async () => {
        const stream = openStream();
        let release: (url: string) => void = () => undefined;
        const pending = stream.connect(
            () => new Promise<string>((resolve) => {
                release = resolve;
            }),
            { onOpen: vi.fn(), onMessage: vi.fn(), onError: vi.fn() }
        );

        stream.close();
        release('/api/sse?ticket=late');
        await pending;

        expect(FakeEventSource.instances).toHaveLength(0);
        expect(stream.openCount).toBe(0);
    });

    it('ignores events from a stream that is no longer current', async () => {
        const stream = openStream();
        const onMessage = vi.fn();
        await stream.connect(async () => '/api/sse?ticket=one', {
            onOpen: vi.fn(),
            onMessage,
            onError: vi.fn()
        });
        const first = FakeEventSource.instances[0]!;
        await stream.connect(async () => '/api/sse?ticket=two', {
            onOpen: vi.fn(),
            onMessage,
            onError: vi.fn()
        });

        first.emitMessage('{"type":"heartbeat"}');
        FakeEventSource.instances[1]!.emitMessage('{"type":"connected"}');

        expect(onMessage).toHaveBeenCalledTimes(1);
        expect(onMessage).toHaveBeenCalledWith('{"type":"connected"}');
    });

    it('ignores a URL that could not be had once the stream is closed', async () => {
        const stream = openStream();
        let refuse: (reason: Error) => void = () => undefined;
        const pending = stream.connect(
            () => new Promise<string>((_resolve, reject) => {
                refuse = reject;
            }),
            { onOpen: vi.fn(), onMessage: vi.fn(), onError: vi.fn() }
        );

        stream.close();
        refuse(new Error('ticket refused'));

        // A rejection here would make the page reconnect after it asked to be disconnected.
        await expect(pending).resolves.toBeUndefined();
        expect(FakeEventSource.instances).toHaveLength(0);
    });

    it('ignores a URL that could not be had once a later connect has replaced it', async () => {
        const stream = openStream();
        let refuse: (reason: Error) => void = () => undefined;
        const first = stream.connect(
            () => new Promise<string>((_resolve, reject) => {
                refuse = reject;
            }),
            { onOpen: vi.fn(), onMessage: vi.fn(), onError: vi.fn() }
        );
        await stream.connect(async () => '/api/sse?ticket=second', {
            onOpen: vi.fn(),
            onMessage: vi.fn(),
            onError: vi.fn()
        });
        refuse(new Error('ticket refused'));

        await expect(first).resolves.toBeUndefined();
        expect(stream.openCount).toBe(1);
    });

    it('reports a URL that could not be had while the attempt still counts', async () => {
        const stream = openStream();
        await expect(stream.connect(
            async () => {
                throw new Error('ticket refused');
            },
            { onOpen: vi.fn(), onMessage: vi.fn(), onError: vi.fn() }
        )).rejects.toThrow('ticket refused');
    });
});
