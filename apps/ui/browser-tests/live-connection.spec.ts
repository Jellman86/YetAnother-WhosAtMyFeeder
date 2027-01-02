import { expect, test, type Page } from '@playwright/test';

// The real App shell with /api mocked here and a stand-in EventSource that counts itself. A browser
// gives one host six connections over plain HTTP, so a tab must never hold two live streams, nor one
// while it is hidden away in the back/forward cache.
const owner = { auth_required: true, is_authenticated: true, needs_initial_setup: false, birdnet_enabled: false, username: 'owner' };

interface Streams { opened: number; open: number }
type Ticket = 'granted' | 'refused';
/** The first load compiles the app, which a busy machine does slowly. */
const FIRST_LOAD = { timeout: 20_000 };

async function openApp(page: Page, { fontMs = 0, ticket }: { fontMs?: number; ticket: () => Promise<Ticket> }): Promise<{ tickets: number }> {
    const asked = { tickets: 0 };
    await page.addInitScript(() => {
        localStorage.setItem('auth_token', 'header.payload.signature');
        const open = new Set<unknown>();
        const streams = { opened: 0, get open() { return open.size; } };
        class CountedEventSource {
            onopen: ((event: Event) => void) | null = null;
            onmessage: ((event: { data: string }) => void) | null = null;
            onerror: ((event: Event) => void) | null = null;
            constructor() {
                streams.opened += 1;
                open.add(this);
                setTimeout(() => {
                    if (!open.has(this)) return;
                    this.onopen?.(new Event('open'));
                    this.onmessage?.({ data: '{"type":"connected","message":"ok"}' });
                }, 20);
            }
            close(): void { open.delete(this); }
            addEventListener(): void { /* The app listens through the three handlers above. */ }
        }
        Object.assign(window, { EventSource: CountedEventSource, countedStreams: streams });
    });
    await page.route('https://fonts.gstatic.com/**', route => route.abort());
    await page.route('https://fonts.googleapis.com/**', async route => {
        // A stylesheet that is late holds back the window's load event, and with it `pageshow`.
        await new Promise(resolve => setTimeout(resolve, fontMs));
        await route.fulfill({ contentType: 'text/css', body: '' });
    });
    await page.route('**/health', route => route.fulfill({ json: { status: 'healthy' } }));
    await page.route(url => url.pathname.startsWith('/api/'), async route => {
        const path = new URL(route.request().url()).pathname;
        if (path === '/api/auth/status') return route.fulfill({ json: owner });
        if (path === '/api/events') return route.fulfill({ json: [] });
        if (path === '/api/events/count') return route.fulfill({ json: { count: 0 } });
        if (path === '/api/auth/stream-ticket') {
            asked.tickets += 1;
            const answer = await ticket();
            return answer === 'granted'
                ? route.fulfill({ json: { ticket: `ticket-${asked.tickets}`, expires_in_seconds: 60 } }).catch(() => undefined)
                : route.fulfill({ status: 503, json: { detail: 'Busy' } }).catch(() => undefined);
        }
        return route.fulfill({ status: 503, json: { detail: 'Not part of this fixture' } });
    });
    await page.goto('/about', { waitUntil: 'commit' });
    return asked;
}

const streams = (page: Page): Promise<Streams> => page.evaluate(() => {
    const { opened, open } = (window as unknown as { countedStreams: Streams }).countedStreams;
    return { opened, open };
});

const moveTo = (page: Page, type: 'pagehide' | 'pageshow', persisted: boolean): Promise<boolean> =>
    page.evaluate(([name, kept]) => window.dispatchEvent(new PageTransitionEvent(name as string, { persisted: kept as boolean })), [type, persisted] as const);

test('a page that is slow to finish loading still opens one live stream', async ({ page }) => {
    const asked = await openApp(page, {
        fontMs: 1_500,
        ticket: async () => {
            await new Promise(resolve => setTimeout(resolve, 1_600));
            return 'granted';
        }
    });
    await page.waitForLoadState('load');
    await expect.poll(async () => (await streams(page)).opened, FIRST_LOAD).toBeGreaterThan(0);
    await page.waitForTimeout(3_000);
    expect(await streams(page)).toEqual({ opened: 1, open: 1 });
    expect(asked.tickets).toBe(1);
});

test('a page kept for Back gives up its stream and opens one again when it returns', async ({ page }) => {
    await openApp(page, { ticket: async () => 'granted' });
    await expect.poll(() => streams(page), FIRST_LOAD).toEqual({ opened: 1, open: 1 });
    await moveTo(page, 'pagehide', true);
    expect((await streams(page)).open).toBe(0);
    await moveTo(page, 'pageshow', true);
    await expect.poll(() => streams(page)).toEqual({ opened: 2, open: 1 });
});

test('a page hidden while its ticket is refused stays disconnected', async ({ page }) => {
    let refuse: () => void = () => undefined;
    const refused = new Promise<void>(resolve => { refuse = resolve; });
    let first = true;
    const asked = await openApp(page, {
        ticket: async () => {
            if (!first) return 'granted';
            first = false;
            await refused;
            return 'refused';
        }
    });
    await expect.poll(() => asked.tickets, FIRST_LOAD).toBe(1);
    await moveTo(page, 'pagehide', true);
    refuse();
    await page.waitForTimeout(2_500);
    expect(await streams(page)).toEqual({ opened: 0, open: 0 });
    expect(asked.tickets).toBe(1);
});
