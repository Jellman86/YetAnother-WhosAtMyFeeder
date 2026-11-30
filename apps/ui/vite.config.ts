import { defineConfig, loadEnv, type Plugin } from 'vite'
import { composeAppVersion } from './src/lib/app/app-version.ts';
import { chunksImportingAnEntry, draftLanguagesInBundle, viewScriptCounts, type OutputChunks } from './src/lib/app/bundle-shape.ts';
import { sharedChunkFor } from './src/lib/app/chunk-groups.ts';
import { DRAFT_LANGUAGES } from './src/lib/i18n/languages.ts';
import { svelte } from '@sveltejs/vite-plugin-svelte'
import tailwindcss from '@tailwindcss/vite'
import { execSync } from 'child_process'
import { readFileSync } from 'fs'
import { join } from 'path'

const INITIAL_JAVASCRIPT_BUDGET_BYTES = 500 * 1024;

function enforceInitialJavaScriptBudget(maxBytes: number): Plugin {
    return {
        name: 'yawamf-initial-javascript-budget',
        apply: 'build',
        generateBundle(_options, bundle) {
            for (const entryChunk of Object.values(bundle)) {
                if (entryChunk.type !== 'chunk' || !entryChunk.isEntry) continue;

                const visited = new Set<string>();
                const pending = [entryChunk.fileName];
                let initialBytes = 0;
                while (pending.length > 0) {
                    const fileName = pending.pop();
                    if (!fileName || visited.has(fileName)) continue;
                    visited.add(fileName);
                    const loadedChunk = bundle[fileName];
                    if (!loadedChunk || loadedChunk.type !== 'chunk') continue;
                    initialBytes += loadedChunk.code.length;
                    pending.push(...loadedChunk.imports);
                }

                if (initialBytes > maxBytes) {
                    const actualKiB = Math.ceil(initialBytes / 1024);
                    const budgetKiB = Math.floor(maxBytes / 1024);
                    this.error(
                        `Initial JavaScript for ${entryChunk.fileName} is ${actualKiB} KiB; ` +
                        `the YA-WAMF initial-load budget is ${budgetKiB} KiB. ` +
                        'Move route-only code or locale data behind a dynamic import.'
                    );
                }
            }
        }
    };
}

/**
 * The most scripts a view may need before it draws (src/lib/app/bundle-shape.ts). With the
 * English locale and one library the view draws with (charts, a map), a cold load stays within 12.
 */
const MAX_VIEW_SCRIPTS = 10;

function enforceScriptsPerView(maxScripts: number): Plugin {
    return {
        name: 'yawamf-scripts-per-view',
        apply: 'build',
        generateBundle(_options, bundle) {
            const entryModules = new Set<string>();
            for (const output of Object.values(bundle)) {
                if (output.type === 'chunk' && output.isEntry && output.facadeModuleId) entryModules.add(output.facadeModuleId);
            }
            const chunks: Record<string, OutputChunks[string]> = {};
            for (const output of Object.values(bundle)) {
                if (output.type !== 'chunk') continue;
                chunks[output.fileName] = {
                    isEntry: output.isEntry,
                    holdsEntryCode: output.moduleIds.some((id) => entryModules.has(id)),
                    imports: output.imports,
                    dynamicImports: output.dynamicImports
                };
            }
            const backwards = chunksImportingAnEntry(chunks);
            if (backwards.length > 0) {
                this.error(
                    `A chunk imports the entry, which awaits its locale before it draws, so the page would never load: ${backwards.join(', ')}. ` +
                    'Keep the entry module out of the shell group (vite.config.ts).'
                );
            }
            const over = viewScriptCounts(chunks).filter((view) => view.scripts > maxScripts);
            if (over.length > 0) {
                this.error(
                    `These views need more than ${maxScripts} scripts before they draw: ` +
                    over.map((view) => `${view.view} (${view.scripts})`).join(', ') +
                    '. Shared code belongs in the shared chunks (src/lib/app/chunk-groups.ts).'
                );
            }
        }
    };
}

/**
 * A draft language is offered only in a translator's build (`VITE_DRAFT_LANGUAGES=1`,
 * docs/development/translating.md). An ordinary build that would ship any of a draft, its words or
 * only its name in the language list, fails here rather than reaching someone's feeder.
 */
function keepDraftLanguagesOut(draftsAskedFor: boolean): Plugin {
    return {
        name: 'yawamf-keep-draft-languages-out',
        apply: 'build',
        generateBundle(_options, bundle) {
            if (draftsAskedFor) return;
            const chunks = Object.values(bundle).flatMap((output) =>
                output.type === 'chunk' ? [{ fileName: output.fileName, moduleIds: output.moduleIds, code: output.code }] : []
            );
            const shipped = draftLanguagesInBundle(chunks, DRAFT_LANGUAGES);
            if (shipped.length > 0) {
                this.error(
                    `This build would ship a draft language: ${shipped.join(', ')}. ` +
                    "Read drafts only behind import.meta.env.VITE_DRAFT_LANGUAGES === '1' (src/lib/i18n/language-choices.ts, src/lib/i18n/index.ts)."
                );
            }
        }
    };
}

// Get base version from VERSION file
function getBaseVersion(): string {
    // Check environment variable first
    if (process.env.APP_VERSION_BASE) {
        return process.env.APP_VERSION_BASE;
    }
    try {
        const versionFile = join(__dirname, '..', '..', 'VERSION');
        return readFileSync(versionFile, 'utf-8').trim();
    } catch {
        return '2.2.0'; // Fallback
    }
}

// Get git hash for version tracking
function getGitHash(): string {
    // Check environment variable first (set during Docker build)
    if (process.env.GIT_HASH) {
        return process.env.GIT_HASH;
    }
    // Try to get from git command
    try {
        return execSync('git rev-parse --short HEAD').toString().trim();
    } catch {
        return 'unknown';
    }
}

// Get app branch for version tracking
function getAppBranch(): string {
    // Check environment variable first (set during Docker build)
    if (process.env.APP_BRANCH) {
        return process.env.APP_BRANCH;
    }
    // Try to get from git command
    try {
        return execSync('git rev-parse --abbrev-ref HEAD').toString().trim();
    } catch {
        return 'unknown';
    }
}

const baseVersion = getBaseVersion();
const gitHash = getGitHash();
const appBranch = getAppBranch();

// One rule with the backend: release-like channels (main, stable, a tag) carry no label.
const appVersion = composeAppVersion(baseVersion, appBranch, gitHash);

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => ({
    plugins: [
        tailwindcss(),
        svelte(),
        enforceInitialJavaScriptBudget(INITIAL_JAVASCRIPT_BUDGET_BYTES),
        enforceScriptsPerView(MAX_VIEW_SCRIPTS),
        keepDraftLanguagesOut(loadEnv(mode, __dirname, 'VITE_').VITE_DRAFT_LANGUAGES === '1')
    ],
    define: {
        __APP_VERSION__: JSON.stringify(appVersion),
        __GIT_HASH__: JSON.stringify(gitHash),
        __APP_BRANCH__: JSON.stringify(appBranch),
    },
    build: {
        sourcemap: mode !== 'production',
        chunkSizeWarningLimit: 800,
        rollupOptions: {
            output: {
                // A cold load fetches a handful of scripts, not dozens. Everything the entry loads up
                // front is one shell chunk; code several lazily loaded views share is one `shared`
                // chunk (or `settings`, when only Settings and its tabs share it); the bundler keeps
                // the rest inside the view, dialog or library chunk that loads it, so charts, video
                // and maps stay lazy (src/lib/app/chunk-groups.ts). Rolldown's `codeSplitting`,
                // formerly `advancedChunks`.
                codeSplitting: {
                    groups: [
                        // The entry (index.html, main.ts and App.svelte) stays its own chunk. It awaits
                        // its locale before it draws, and every lazily loaded chunk imports the shell, so
                        // the shell must not hold the entry's code (enforceScriptsPerView checks this).
                        // App.svelte holds the page loaders, so it names every page's file: kept out of
                        // the shell, a change to one page renames that page and the entry, and the shell
                        // and every other chunk keep their names and stay cached (npm run check:cache).
                        { name: 'shell', tags: ['$initial'], test: (id) => !/[\\/](index\.html|src[\\/]main\.ts|src[\\/]App\.svelte)$/.test(id), priority: 2 },
                        // A shared chunk takes only the modules named for it, not their dependencies too:
                        // otherwise `dialogs` and `setup` pull in code every view needs, and each view
                        // then loads them. The chunks stay acyclic: shell, then shared, then the rest.
                        { name: (id, context) => sharedChunkFor(id, context), priority: 1, includeDependenciesRecursively: false }
                    ]
                }
            }
        }
    },
    // The app is served both at the site root and under the Home Assistant ingress
    // sub-path (/api/yawamf/ingress). Resolve JS/CSS asset references relative to the
    // importing module (import.meta.url), so lazily-imported chunks and their CSS
    // (e.g. Leaflet) load correctly under either base. The entry HTML keeps absolute
    // /assets/ URLs, which the HA ingress proxy rewrites to the sub-path.
    experimental: {
        renderBuiltUrl(_filename, { hostType }) {
            if (hostType === 'html') {
                return undefined;
            }
            return { relative: true };
        }
    },
    server: {
        host: true,
        port: 3000,
        // Playwright writes traces holding generated HTML while the fixtures are served; watching
        // them reloads pages under test. Vite only skips Playwright's default `test-results`.
        watch: {
            ignored: ['**/playwright-results/**', '**/playwright-report/**']
        },
        proxy: {
            '/api': {
                target: process.env.VITE_BACKEND_PROXY_TARGET || 'http://yawamf-backend:8000',
                changeOrigin: true,
            },
            // The backend serves its liveness probe at /health (no /api prefix);
            // the Model Manager reads it, so the dev proxy must forward it too.
            '/health': {
                target: process.env.VITE_BACKEND_PROXY_TARGET || 'http://yawamf-backend:8000',
                changeOrigin: true,
            }
        }
    },
    test: {
        environment: 'node',
        include: ['src/**/*.test.ts']
    }
}));
