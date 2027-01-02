interface LiveStreamHandlers {
    onOpen(): void;
    onMessage(data: string): void;
    onError(event: Event): void;
}

interface LiveStream {
    connect(resolveUrl: () => Promise<string>, handlers: LiveStreamHandlers): Promise<void>;
    close(): void;
    readonly openCount: number;
}

/**
 * One EventSource per tab. HTTP/1.1 browsers keep only a handful of connections
 * to a host, and a leftover stream occupies one of them until the tab is closed.
 *
 * `connect` waits for the URL (a signed-in session mints a ticket first). A later
 * connect or `close` during that wait must not leave the earlier attempt free to
 * open a second stream.
 */
export function createLiveStream(options: {
    createSource?: (url: string) => EventSource;
} = {}): LiveStream {
    const createSource = options.createSource ?? ((url: string) => new EventSource(url));
    let generation = 0;
    let current: EventSource | null = null;
    const opened = new Set<EventSource>();

    function closeAll(): void {
        generation += 1;
        for (const source of opened) source.close();
        opened.clear();
        current = null;
    }

    return {
        async connect(resolveUrl, handlers): Promise<void> {
            closeAll();
            const attempt = generation;
            let url: string;
            try {
                url = await resolveUrl();
            } catch (error) {
                // Nobody is waiting for a closed or replaced attempt; reporting it would reconnect the page.
                if (attempt !== generation) return;
                throw error;
            }
            if (attempt !== generation) return;

            for (const source of opened) source.close();
            opened.clear();

            const source = createSource(url);
            opened.add(source);
            current = source;

            source.onopen = () => {
                if (current !== source) return;
                handlers.onOpen();
            };
            source.onmessage = (event) => {
                if (current !== source) return;
                handlers.onMessage(event.data);
            };
            source.onerror = (event) => {
                if (current !== source) return;
                source.close();
                opened.delete(source);
                current = null;
                handlers.onError(event);
            };
        },
        close(): void {
            closeAll();
        },
        get openCount(): number {
            return opened.size;
        }
    };
}
