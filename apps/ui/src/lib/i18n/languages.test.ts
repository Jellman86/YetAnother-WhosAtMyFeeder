// @ts-expect-error -- node:fs resolves at runtime, not in the app tsconfig
import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';
import { getMessageFormatter } from 'svelte-i18n';

import { authoredLocale } from './authored-locales';
import { lintDictionaries } from './copy-lint';
import { DRAFT_LANGUAGES, DRAFT_LOCALES, LANGUAGES, PUBLISHED_LOCALES, languagesOffered } from './languages';
import i18nSource from './index.ts?raw';
import choicesSource from './language-choices.ts?raw';
import languagesSource from './languages.ts?raw';
import sidebarPicker from '../components/LanguageSelector.svelte?raw';
import settingsPicker from '../components/settings/AppearanceSettings.svelte?raw';
import notificationPicker from '../components/settings/NotificationSettings.svelte?raw';
import fontChoice from '../components/settings/AccessibilitySettings.svelte?raw';
import setupPicker from '../components/setup/WelcomeStep.svelte?raw';

const serverLanguagesSource = readFileSync(new URL('../../../../../backend/app/utils/language.py', import.meta.url), 'utf8') as string;
const authoredFiles = import.meta.glob<string>('./locales/**/*', { eager: true, query: '?raw', import: 'default' });

type Leaf = [key: string, value: unknown];

function leaves(value: unknown, prefix = ''): Leaf[] {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return [[prefix, value]];
    return Object.entries(value).flatMap(([key, child]) => leaves(child, prefix ? `${prefix}.${key}` : key));
}

type MessageAst = ReturnType<ReturnType<typeof getMessageFormatter>['getAst']>;
// Element types from the ICU parser that carry no argument name: literal text and the plural `#`.
const LITERAL_ELEMENT = 0;
const POUND_ELEMENT = 7;

function argumentNames(elements: MessageAst): string[] {
    return elements.flatMap((element) => {
        const branches = 'options' in element
            ? Object.values(element.options as Record<string, { value: MessageAst }>).flatMap((option) => argumentNames(option.value))
            : [];
        if (element.type === LITERAL_ELEMENT || element.type === POUND_ELEMENT) return branches;
        return [String(element.value), ...branches];
    });
}

/** The placeholders a message reads; throws when the message is not valid ICU. */
function placeholders(message: string): string[] {
    return [...new Set(argumentNames(getMessageFormatter(message).getAst()))].sort();
}

/** What a partial translation must already get right, as "key: problem" lines. */
function draftProblems(draft: Record<string, unknown>, english: Record<string, unknown>): string[] {
    const englishLeaves = new Map(leaves(english));
    return leaves(draft).flatMap(([key, value]) => {
        const source = englishLeaves.get(key);
        if (typeof source !== 'string') return [`${key}: English has no such key`];
        if (typeof value !== 'string' || value.trim() === '') return [`${key}: leave a key out until it is translated`];
        try {
            const [mine, theirs] = [placeholders(value), placeholders(source)];
            return mine.join() === theirs.join() ? [] : [`${key}: placeholders {${mine}} differ from English {${theirs}}`];
        } catch (error: unknown) {
            return [`${key}: not a valid ICU message (${error instanceof Error ? error.message : String(error)})`];
        }
    });
}

describe('the one list of languages', () => {
    it('lists each language once, by a two-letter code and its own name', () => {
        const all = [...LANGUAGES, ...DRAFT_LANGUAGES];
        expect(all.map(({ code }) => code).filter((code) => !/^[a-z]{2}$/.test(code))).toEqual([]);
        expect(new Set(all.map(({ code }) => code)).size).toBe(all.length);
        expect(new Set(all.map(({ name }) => name)).size).toBe(all.length);
        expect(PUBLISHED_LOCALES[0]).toBe('en');
    });

    it('offers only published languages, and a draft only when drafts are asked for', () => {
        expect(languagesOffered(false).map(({ code }) => code)).toEqual([...PUBLISHED_LOCALES]);
        const withDrafts = languagesOffered(true);
        expect(withDrafts.map(({ code }) => code)).toEqual([...PUBLISHED_LOCALES, ...DRAFT_LOCALES]);
        for (const { code, name } of DRAFT_LANGUAGES) {
            expect(withDrafts.find((language) => language.code === code)?.name).toBe(`${name} (draft)`);
        }
    });

    it('is what every picker reads, so none keeps a list of its own', () => {
        for (const [picker, source] of Object.entries({ sidebarPicker, settingsPicker, setupPicker, notificationPicker, fontChoice })) {
            expect(/from '(?:\.\.\/)+i18n\/(?:languages|language-choices)'/.test(source), `${picker} reads the list`).toBe(true);
            for (const { code, name } of LANGUAGES) {
                if (code === 'en') continue;
                expect(source.includes(name), `${picker} names ${name} itself`).toBe(false);
            }
        }
        // Notifications are written by the server, which has no words for a draft.
        expect(notificationPicker).toContain('{#each LANGUAGES as');
        expect(notificationPicker).not.toContain('LANGUAGE_CHOICES');
    });

    it('adds drafts to the choices only where a build asks for them, in words the bundler can drop', () => {
        expect(choicesSource).toContain("import.meta.env.VITE_DRAFT_LANGUAGES === '1' ? languagesOffered(true) : LANGUAGES");
        expect(languagesSource, 'vite.config.ts reads languages.ts, where no build-time value exists').not.toContain('import.meta.env');
    });

    it('matches the languages the server answers in', () => {
        const declared = /^SUPPORTED_LANGUAGES[^=]*=\s*\(([^)]*)\)/m.exec(serverLanguagesSource)?.[1] ?? '';
        const server = [...declared.matchAll(/"([a-z]{2})"/g)].map((match) => match[1]);
        expect(server.sort(), 'publishing a language also adds it to backend/app/utils/language.py and backend/locales/').toEqual(
            [...PUBLISHED_LOCALES].sort()
        );
    });
});

describe('language delivery', () => {
    it('registers a published language for everyone, and a draft only where drafts are asked for', () => {
        const draftBlock = /if \(import\.meta\.env\.VITE_DRAFT_LANGUAGES === '1'\) \{([^}]*)\}/.exec(i18nSource)?.[1] ?? '';
        const outside = i18nSource.replace(draftBlock, '');
        for (const code of DRAFT_LOCALES) {
            const registration = `registerLocaleWithRetry('${code}', () => import('./locales/${code}'));`;
            expect(draftBlock, `${code} is registered with the drafts`).toContain(registration);
            expect(outside, `${code} is registered nowhere else`).not.toContain(`./locales/${code}'`);
        }
        for (const code of PUBLISHED_LOCALES) {
            expect(outside, `${code} is registered for everyone`).toContain(`registerLocaleWithRetry('${code}', () => import('./locales/${code}'));`);
        }
    });

    it('has a loader module for every language, and no files for a language that is not listed', () => {
        const listed = new Set<string>([...PUBLISHED_LOCALES, ...DRAFT_LOCALES]);
        for (const code of listed) {
            expect(authoredFiles[`./locales/${code}.ts`], `locales/${code}.ts`).toContain(
                `import.meta.glob<LocaleDictionary>('./${code}/*.json'`
            );
        }
        const unlisted = Object.keys(authoredFiles).filter((path) => !listed.has(/^\.\/locales\/([^/.]+)/.exec(path)?.[1] ?? ''));
        expect(unlisted, 'add the language to DRAFT_LANGUAGES in languages.ts').toEqual([]);
    });
});

describe('a published language is complete', () => {
    const english = new Set(leaves(authoredLocale('en')).map(([key]) => key));

    it.each(PUBLISHED_LOCALES.filter((code) => code !== 'en'))('%s has every English key and no other', (code) => {
        const keys = new Set(leaves(authoredLocale(code)).map(([key]) => key));
        expect([...english].filter((key) => !keys.has(key)), 'missing').toEqual([]);
        expect([...keys].filter((key) => !english.has(key)), 'not in English').toEqual([]);
    });
});

describe('a draft language may be unfinished, and is correct as far as it goes', () => {
    it('finds a stray key, a changed placeholder, broken ICU and an empty string', () => {
        const english = { nav: { about: 'About', count: '{count, plural, one {# visit} other {# visits}}', hello: 'Hello {name}' } };
        expect(draftProblems({ nav: { about: 'O aplikacji' } }, english)).toEqual([]);
        expect(
            draftProblems({ nav: { count: '{count, plural, one {# wizyta} few {# wizyty} many {# wizyt} other {# wizyty}}' } }, english)
        ).toEqual([]);
        expect(draftProblems({ nav: { abuot: 'O aplikacji' } }, english)).toEqual(['nav.abuot: English has no such key']);
        expect(draftProblems({ nav: { hello: 'Cześć {imie}' } }, english)).toEqual([
            'nav.hello: placeholders {imie} differ from English {name}'
        ]);
        expect(draftProblems({ nav: { count: '{count, plural, one {# wizyta}' } }, english)[0]).toMatch(/^nav\.count: not a valid ICU message/);
        expect(draftProblems({ nav: { about: '' } }, english)).toEqual(['nav.about: leave a key out until it is translated']);
    });

    it.each([...DRAFT_LOCALES])('%s uses only English keys, with their placeholders, in valid ICU', (code) => {
        expect(draftProblems(authoredLocale(code), authoredLocale('en'))).toEqual([]);
    });

    it.each([...DRAFT_LOCALES])('%s follows the glossary from its first string, with no baseline', (code) => {
        const report = lintDictionaries({ en: authoredLocale('en'), [code]: authoredLocale(code) });
        const findings = report.lines.filter((line) => line.split(' ')[1] === code && !line.startsWith('missing-key '));
        expect(findings, 'reword to follow docs/standards/glossary.md').toEqual([]);
    });
});
