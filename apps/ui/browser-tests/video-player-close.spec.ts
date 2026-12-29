import { expect, test, type Locator, type Page, type Route } from '@playwright/test';
import { replayFeeder } from './accessibility-mock';

/**
 * A player that has gone must be gone: whatever it was waiting for when it closed may still answer,
 * and that answer must not reach the page, start sound, or touch the player opened next. The page
 * takes back the player's props as it closes, so a late step that reads one throws, and the page's
 * error boundary then replaces everything with "This page stopped working".
 *
 * Every response is held open by the test and answered on purpose, so no case depends on timing.
 */
const READY = { timeout: 15_000 };

type Asset = 'hls probe' | 'hls master' | 'hls playlist' | 'clip probe' | 'clip' | 'visit probe'
    | 'share info' | 'share create' | 'share list' | 'share update' | 'share revoke';
type Reply = { status: number; contentType?: string; headers?: Record<string, string>; body?: string } | 'fail';
type Answer = Reply | 'hold';

const MANIFEST = { status: 200, contentType: 'application/vnd.apple.mpegurl', body: '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=200000,RESOLUTION=320x180\nindex.m3u8\n' };
const MISSING = { status: 404 };
const READY_CLIP = { status: 200 };
const LINK = { id: 7, event_id: 'event', watermark_label: 'Owner', created_by: 'owner', is_active: true, created_at: '2026-01-01T00:00:00Z', expires_at: '2030-01-01T00:00:00Z', remaining_seconds: 3600 };
const json = (body: unknown, status = 200): Reply => ({ status, contentType: 'application/json', body: JSON.stringify(body) });

/** Ten seconds of tone: a clip both browsers can play with sound, made here rather than stored. */
function tone(): string {
    const rate = 8000;
    const samples = rate * 10;
    const bytes = new Uint8Array(44 + samples);
    const view = new DataView(bytes.buffer);
    const text = (at: number, value: string) => [...value].forEach((letter, i) => view.setUint8(at + i, letter.charCodeAt(0)));
    text(0, 'RIFF'); view.setUint32(4, 36 + samples, true); text(8, 'WAVEfmt ');
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, rate, true); view.setUint32(28, rate, true); view.setUint16(32, 1, true); view.setUint16(34, 8, true);
    text(36, 'data'); view.setUint32(40, samples, true);
    for (let i = 0; i < samples; i += 1) bytes[44 + i] = 128 + Math.round(40 * Math.sin((2 * Math.PI * 440 * i) / rate));
    // Typed locally: the UI has no Node type package, and Playwright takes a binary body as a Buffer.
    const { Buffer } = globalThis as unknown as { Buffer: { from(source: ArrayBuffer): string } };
    return Buffer.from(bytes.buffer);
}

interface Play {
    element: HTMLMediaElement;
    muted: boolean;
    reject: (name: string) => void;
}
interface PlayerWatch {
    problems: string[];
    plays: Play[];
    shared: string[];
    /** `refuse sound` is a browser's autoplay policy; `manual` leaves each answer to the test. */
    mode: 'browser' | 'refuse sound' | 'manual';
}
type Watched = Window & { playerWatch: PlayerWatch };

class Feeder {
    readonly asked: Asset[] = [];
    private readonly held: { asset: Asset; route: Route }[] = [];

    constructor(readonly page: Page, private readonly answers: Partial<Record<Asset, Answer>>) {}

    set(asset: Asset, answer: Answer): void {
        this.answers[asset] = answer;
    }

    private assetFor(route: Route): Asset | null {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        if (path === '/api/video-share') return 'share create';
        if (/^\/api\/video-share\/[^/]+\/links$/.test(path)) return 'share list';
        if (/^\/api\/video-share\/[^/]+\/links\/\d+$/.test(path)) return 'share update';
        if (/^\/api\/video-share\/[^/]+\/links\/\d+\/revoke$/.test(path)) return 'share revoke';
        if (/^\/api\/video-share\/[^/]+$/.test(path)) return 'share info';
        if (path.endsWith('/recording-clip.mp4')) return 'visit probe';
        // The player asks with fetch whether a source exists; the browser or hls.js then reads it.
        if (path.endsWith('/master.m3u8')) return request.resourceType() === 'fetch' ? 'hls probe' : 'hls master';
        if (path.endsWith('/index.m3u8')) return 'hls playlist';
        if (path.endsWith('/clip.mp4')) return request.method() === 'HEAD' ? 'clip probe' : 'clip';
        return null;
    }

    async listen(): Promise<void> {
        await this.page.route((url) => /^\/api\/(?:video-share(?:\/|$)|frigate\/[^/]+\/(?:recording-)?(?:clip\.mp4|hls\/))/.test(url.pathname), async (route) => {
            const asset = this.assetFor(route);
            if (!asset) return route.fallback();
            this.asked.push(asset);
            const answer = this.answers[asset] ?? MISSING;
            if (answer === 'hold') {
                this.held.push({ asset, route });
                return;
            }
            await this.reply(route, answer);
        });
    }

    private async reply(route: Route, answer: Reply): Promise<void> {
        // A closed player has usually cancelled the request; answering one nobody awaits is not a failure.
        await (answer === 'fail' ? route.abort('failed') : route.fulfill(answer)).catch(() => {});
    }

    async waitingOn(asset: Asset): Promise<void> {
        await expect.poll(() => this.held.some((entry) => entry.asset === asset), { ...READY, message: `the player is waiting on the ${asset}` }).toBe(true);
    }

    async answerHeld(answer: Reply, only?: Asset): Promise<void> {
        for (const entry of this.held.splice(0)) {
            if (only && entry.asset !== only) this.held.push(entry);
            else await this.reply(entry.route, answer);
        }
        await this.page.waitForTimeout(200);
    }
}

interface Options {
    path?: string;
    mode?: PlayerWatch['mode'];
    /** What browsers without native HLS do: the player loads hls.js. */
    hlsJs?: boolean;
}

async function openPage(page: Page, answers: Partial<Record<Asset, Answer>>, { path = '/events', mode = 'browser', hlsJs = false }: Options = {}): Promise<Feeder> {
    await page.addInitScript(([playMode, withoutNativeHls]) => {
        const watch: PlayerWatch = { problems: [], plays: [], shared: [], mode: playMode };
        (window as unknown as Watched).playerWatch = watch;
        const described = (reason: unknown) => (reason instanceof Error ? `${reason.name}: ${reason.message}\n${reason.stack}` : String(reason));
        addEventListener('unhandledrejection', (event) => watch.problems.push(`unhandled rejection: ${described(event.reason)}`));
        addEventListener('error', (event) => watch.problems.push(`error: ${described(event.error ?? event.message)}`));

        const browserPlay = HTMLMediaElement.prototype.play;
        HTMLMediaElement.prototype.play = function play(this: HTMLMediaElement): Promise<void> {
            const entry: Play = { element: this, muted: this.muted, reject: () => {} };
            watch.plays.push(entry);
            if (watch.mode === 'manual') {
                return new Promise((_resolve, reject) => {
                    entry.reject = (name) => reject(new DOMException('Answered by the test', name));
                });
            }
            if (watch.mode === 'refuse sound' && !this.muted) return Promise.reject(new DOMException('Sound needs a gesture', 'NotAllowedError'));
            return browserPlay.call(this);
        };
        if (withoutNativeHls) {
            const canPlayType = HTMLMediaElement.prototype.canPlayType;
            HTMLMediaElement.prototype.canPlayType = function (type: string) {
                return type.includes('mpegurl') ? '' : canPlayType.call(this, type);
            };
        }
        const share = (data?: ShareData) => { watch.shared.push(String(data?.url)); return Promise.resolve(); };
        Object.defineProperty(navigator, 'share', { configurable: true, value: share });
        Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: (url: string) => share({ url }) } });
    }, [mode, hlsJs] as const);
    await replayFeeder(page, 'light');
    const feeder = new Feeder(page, answers);
    await feeder.listen();
    await page.goto(path);
    return feeder;
}

const opener = (page: Page): Locator => page.locator('button[aria-label^="Play video of"]').first();
const player = (page: Page): Locator => page.locator('[role="dialog"]', { has: page.locator('[data-video-player-frame]') });

/** Opened from the keyboard, so every browser knows where focus has to return to. */
async function openPlayer(page: Page): Promise<void> {
    await expect(opener(page)).toBeVisible(READY);
    await opener(page).focus();
    await page.keyboard.press('Enter');
    await expect(player(page)).toBeVisible(READY);
    await expect(player(page).getByRole('button', { name: 'Close video' })).toBeFocused();
}

const CLOSE = {
    'the close button': (page: Page) => player(page).getByRole('button', { name: 'Close video' }).click(),
    'Escape': (page: Page) => page.keyboard.press('Escape'),
    'the backdrop': (page: Page) => page.mouse.click(5, 400),
    'browser Back': async (page: Page) => { await page.goBack(); }
};

const playCount = (page: Page): Promise<number> => page.evaluate(() => (window as unknown as Watched).playerWatch.plays.length);
const waitForPlay = (page: Page, count = 1): Promise<void> => expect.poll(() => playCount(page), { ...READY, message: 'play attempts' }).toBe(count);
const rejectPlay = (page: Page, index: number, name: string): Promise<void> =>
    page.evaluate(async ([at, reason]) => {
        (window as unknown as Watched).playerWatch.plays[at].reject(reason);
        await new Promise((done) => setTimeout(done, 50));
    }, [index, name] as const);

async function expectNoCrash(page: Page): Promise<void> {
    expect(await page.evaluate(() => (window as unknown as Watched).playerWatch.problems)).toEqual([]);
    await expect(page.getByText('This page stopped working')).toHaveCount(0);
}

async function expectGone(page: Page, playsAtClose: number): Promise<void> {
    await expectNoCrash(page);
    await expect(player(page)).toHaveCount(0);
    const left = await page.evaluate(() => {
        const { plays } = (window as unknown as Watched).playerWatch;
        return {
            plays: plays.length,
            // A clip that failed to load has nothing left to play, whatever its element still says.
            stillPlayable: plays.filter(({ element }) => !element.error && (!element.paused || element.hasAttribute('src'))).length,
            bodyPosition: document.body.style.position,
            overflow: document.body.style.overflow + document.documentElement.style.overflow
        };
    });
    expect(left).toEqual({ plays: playsAtClose, stillPlayable: 0, bodyPosition: '', overflow: '' });
    await expect(opener(page)).toBeFocused();
}

const STAGES: { name: string; answers: Partial<Record<Asset, Answer>>; until: Asset | 'playing'; plays: number; late: Reply; hlsJs?: boolean }[] = [
    { name: 'it is asking whether HLS exists', answers: { 'hls probe': 'hold' }, until: 'hls probe', plays: 0, late: MANIFEST },
    { name: 'the browser is loading HLS', answers: { 'hls probe': MANIFEST, 'hls master': 'hold' }, until: 'hls master', plays: 1, late: MANIFEST },
    { name: 'hls.js is loading HLS', answers: { 'hls probe': MANIFEST, 'hls master': MANIFEST, 'hls playlist': 'hold' }, until: 'hls playlist', plays: 1, late: MISSING, hlsJs: true },
    { name: 'it is asking whether the MP4 exists', answers: { 'clip probe': 'hold' }, until: 'clip probe', plays: 0, late: READY_CLIP },
    { name: 'the MP4 is loading', answers: { 'clip probe': READY_CLIP, clip: 'hold' }, until: 'clip', plays: 1, late: MISSING },
    { name: 'the clip is playing with sound', answers: { 'clip probe': READY_CLIP, clip: { status: 200, contentType: 'audio/wav', body: tone() } }, until: 'playing', plays: 1, late: MISSING }
];

for (const stage of STAGES) {
    for (const [method, close] of Object.entries(CLOSE)) {
        test(`closing with ${method} while ${stage.name} leaves the page as it was`, async ({ page }) => {
            const feeder = await openPage(page, stage.answers, { hlsJs: stage.hlsJs });
            await openPlayer(page);
            if (stage.until === 'playing') {
                await expect.poll(() => player(page).locator('video').evaluate((video: HTMLVideoElement) => !video.paused && !video.muted && video.currentTime > 0), READY).toBe(true);
            } else {
                await feeder.waitingOn(stage.until);
            }
            await waitForPlay(page, stage.plays);

            await close(page);
            await expect(player(page)).toHaveCount(0);
            await page.waitForTimeout(100);
            await expectGone(page, stage.plays);
            await feeder.answerHeld(stage.late);
            await expectGone(page, stage.plays);
        });
    }
}

test('opening and closing quickly leaves only the last player, playing with its sound on', async ({ page }) => {
    const feeder = await openPage(page, { 'clip probe': READY_CLIP, clip: 'hold' });
    for (let round = 1; round <= 5; round += 1) {
        await openPlayer(page);
        await waitForPlay(page, round);
        await page.keyboard.press('Escape');
        await expectGone(page, round);
    }
    await openPlayer(page);
    await waitForPlay(page, 6);
    await feeder.answerHeld(MISSING, 'hls probe');
    await expectNoCrash(page);
    await expect(player(page).locator('video')).toHaveJSProperty('muted', false);
    expect(await playCount(page)).toBe(6);
});

test('a refused play that is answered after closing is not tried again', async ({ page }) => {
    await openPage(page, { 'clip probe': READY_CLIP, clip: 'hold' }, { mode: 'manual' });
    await openPlayer(page);
    await waitForPlay(page);
    await page.keyboard.press('Escape');
    await expect(player(page)).toHaveCount(0);
    await rejectPlay(page, 0, 'NotAllowedError');
    await expectGone(page, 1);

    // The muted second try may be the one still waiting when the player closes.
    await openPlayer(page);
    await waitForPlay(page, 2);
    await rejectPlay(page, 1, 'NotAllowedError');
    await waitForPlay(page, 3);
    await page.keyboard.press('Escape');
    await expect(player(page)).toHaveCount(0);
    await rejectPlay(page, 2, 'NotAllowedError');
    await expectGone(page, 3);
});

test('Retry starts afresh: the failed attempt neither mutes nor restarts it', async ({ page }) => {
    const feeder = await openPage(page, { 'clip probe': READY_CLIP, clip: MISSING }, { mode: 'manual' });
    await openPlayer(page);
    await waitForPlay(page);
    const retry = player(page).getByRole('button', { name: 'Retry' });
    await expect(retry).toBeVisible(READY);
    feeder.set('clip', 'hold');
    await retry.click();
    await waitForPlay(page, 2);
    await rejectPlay(page, 0, 'NotAllowedError');
    await expect(player(page).locator('video')).toHaveJSProperty('muted', false);
    expect(await playCount(page)).toBe(2);

    await page.keyboard.press('Escape');
    await expect(player(page)).toHaveCount(0);
    await rejectPlay(page, 1, 'AbortError');
    await expectGone(page, 2);
});

for (const hlsJs of [false, true]) {
    test(`falling back from HLS to MP4 keeps the sound on (${hlsJs ? 'hls.js' : 'native HLS'})`, async ({ page }) => {
        const feeder = await openPage(page, {
            'hls probe': MANIFEST, 'hls master': hlsJs ? MANIFEST : 'hold', 'hls playlist': 'hold', 'clip probe': READY_CLIP, clip: 'hold'
        }, { hlsJs });
        await openPlayer(page);
        await feeder.waitingOn(hlsJs ? 'hls playlist' : 'hls master');
        await waitForPlay(page);
        // hls.js repeats a playlist that failed to load, but gives up at once on one that is not a playlist.
        feeder.set('hls playlist', { status: 200, contentType: MANIFEST.contentType, body: 'not a playlist' });
        await feeder.answerHeld({ status: 200, contentType: MANIFEST.contentType, body: 'not a playlist' });
        await feeder.waitingOn('clip');
        await page.waitForTimeout(200);
        await expectNoCrash(page);
        const video = player(page).locator('video');
        await expect(video).toHaveJSProperty('muted', false);
        await expect(video).toHaveAttribute('src', /\/clip\.mp4$/);
        expect(await playCount(page)).toBe(2);
    });
}

test('switching to the full clip keeps the sound on', async ({ page }) => {
    const feeder = await openPage(page, { 'hls probe': MANIFEST, 'hls master': 'hold', 'visit probe': 'hold' });
    await openPlayer(page);
    await feeder.waitingOn('hls master');
    await waitForPlay(page);
    await feeder.answerHeld({ status: 200, headers: { 'X-YAWAMF-Recording-Clip-State': 'complete' } }, 'visit probe');
    await expect(player(page).getByText('Full clip', { exact: false }).first()).toBeVisible();
    await expect(player(page).locator('video')).toHaveAttribute('src', /\/recording-hls\/master\.m3u8$/);
    await page.waitForTimeout(200);
    await expectNoCrash(page);
    await expect(player(page).locator('video')).toHaveJSProperty('muted', false);
    expect(await playCount(page)).toBe(2);
});

test('a browser that refuses sound still plays the clip muted', async ({ page }) => {
    await openPage(page, { 'clip probe': READY_CLIP, clip: { status: 200, contentType: 'audio/wav', body: tone() } }, { mode: 'refuse sound' });
    await openPlayer(page);
    await waitForPlay(page, 2);
    await expect.poll(() => player(page).locator('video').evaluate((video: HTMLVideoElement) => !video.paused && video.muted && video.currentTime > 0), READY).toBe(true);
    await expectNoCrash(page);
});

test('pausing a clip that is still loading keeps it paused', async ({ page }) => {
    const feeder = await openPage(page, { 'clip probe': READY_CLIP, clip: 'hold' });
    await openPlayer(page);
    await feeder.waitingOn('clip');
    await waitForPlay(page);
    const video = player(page).locator('video');
    await video.evaluate((element: HTMLVideoElement) => element.pause());
    await page.waitForTimeout(100);
    await expect(video).toHaveJSProperty('paused', true);
    await expect(video).toHaveJSProperty('muted', false);
    expect(await playCount(page)).toBe(1);
});

test('a full-clip check that fails after closing does not reach the page', async ({ page }) => {
    const feeder = await openPage(page, { 'visit probe': 'hold', 'hls probe': 'hold' });
    await openPlayer(page);
    await feeder.waitingOn('visit probe');
    await page.keyboard.press('Escape');
    await expect(player(page)).toHaveCount(0);
    await feeder.answerHeld('fail');
    await expectGone(page, 0);

    // A proxy that refuses HEAD is asked again with GET, after the player has gone.
    await openPlayer(page);
    await feeder.waitingOn('visit probe');
    await page.keyboard.press('Escape');
    await expect(player(page)).toHaveCount(0);
    feeder.set('visit probe', MISSING);
    await feeder.answerHeld({ status: 405 });
    await expectGone(page, 0);
});

test('an hls.js download that fails after closing does not reach the page', async ({ page }) => {
    let library: Route | null = null;
    await page.route(/\/hls[._]+js/, (route) => { library = route; });
    await openPage(page, { 'hls probe': MANIFEST }, { hlsJs: true });
    await openPlayer(page);
    await expect.poll(() => library !== null, READY).toBe(true);
    await page.keyboard.press('Escape');
    await expect(player(page)).toHaveCount(0);
    await (library as Route | null)?.abort('failed');
    await page.waitForTimeout(200);
    await expectGone(page, 0);
});

test('shared-clip details that fail after closing do not reach the page', async ({ page }) => {
    const feeder = await openPage(page, { 'hls probe': 'hold', 'share info': 'hold' }, { path: '/events?event=1794671895.363257-to87lz&video=1&share=token' });
    await expect(player(page)).toBeVisible(READY);
    await feeder.waitingOn('share info');
    await page.keyboard.press('Escape');
    await expect(player(page)).toHaveCount(0);
    await feeder.answerHeld(json({ detail: 'Expired' }, 404));
    await expectNoCrash(page);
});

const SHARE_ACTIONS: { name: string; asset: Asset; start: (page: Page) => Promise<void>; done: Reply }[] = [
    { name: 'Share link', asset: 'share create', done: json({ ...LINK, link_id: 7, share_url: 'http://example.test/share' }),
        start: (page) => player(page).getByRole('button', { name: 'Share link' }).click() },
    { name: 'Manage links', asset: 'share list', done: json({ event_id: 'event', links: [LINK] }),
        start: (page) => player(page).getByRole('button', { name: 'Manage links' }).click() },
    { name: 'Create and copy link', asset: 'share create', done: json({ ...LINK, link_id: 7, share_url: 'http://example.test/share' }),
        start: async (page) => {
            await player(page).getByRole('button', { name: 'Manage links' }).click();
            await player(page).getByRole('button', { name: 'Create and copy link' }).click();
        } },
    { name: 'Save', asset: 'share update', done: json(LINK),
        start: async (page) => {
            await player(page).getByRole('button', { name: 'Manage links' }).click();
            await player(page).getByRole('button', { name: 'Save', exact: true }).click();
        } },
    { name: 'Revoke', asset: 'share revoke', done: json({ status: 'revoked', event_id: 'event', link_id: 7 }),
        start: async (page) => {
            await player(page).getByRole('button', { name: 'Manage links' }).click();
            await player(page).getByRole('button', { name: 'Revoke', exact: true }).click();
        } }
];

for (const action of SHARE_ACTIONS) {
    for (const outcome of ['succeeds', 'fails'] as const) {
        test(`${action.name} that ${outcome} after closing does not reach the page`, async ({ page }) => {
            const feeder = await openPage(page, { 'hls probe': 'hold', 'share list': json({ event_id: 'event', links: [LINK] }), [action.asset]: 'hold' });
            await openPlayer(page);
            await action.start(page);
            await feeder.waitingOn(action.asset);
            const lists = feeder.asked.filter((asset) => asset === 'share list').length;
            await page.keyboard.press('Escape');
            await expect(player(page)).toHaveCount(0);
            await feeder.answerHeld(outcome === 'succeeds' ? action.done : json({ detail: 'Not now' }, 500), action.asset);
            await expectGone(page, 0);
            // The closed player has no list of links left to refresh.
            expect(feeder.asked.filter((asset) => asset === 'share list')).toHaveLength(lists);
        });
    }
}
