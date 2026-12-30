# Translating YA-WAMF

How to add a language to the web app, or improve one that is there. You need Git and Node.js 22; you
do not need Python, Frigate or a camera.

A new language starts as a **draft**. A draft lives in the repository and is checked on every pull
request, but it may be unfinished: it is left out of the language pickers and of the released app
until it is complete. You can therefore send your work in several small pull requests and none of
them has to translate everything.

## Where the words are

| What | Where |
|---|---|
| The list of languages | [`apps/ui/src/lib/i18n/languages.ts`](../../apps/ui/src/lib/i18n/languages.ts) |
| The app's words | `apps/ui/src/lib/i18n/locales/<code>/<domain>.json`, 43 files per language |
| English, the source | `apps/ui/src/lib/i18n/locales/en/` |
| How things are named | [`docs/standards/glossary.md`](../standards/glossary.md) |

Each file is one part of the app (`dashboard.json`, `settings.json`, `events.json`), and its name is
the first part of every key in it: `"about"` in `nav.json` is `nav.about`. English is the fallback,
so a key a language does not have shows in English.

Bird names are not in these files. They come from the server (see
[Bird names and notifications](#bird-names-and-notifications)).

## Add a language

Polish (`pl`) is already listed as a draft, so for Polish start at step 3.

1. Add the language to `DRAFT_LANGUAGES` in `languages.ts`: its two-letter
   [ISO 639-1](https://en.wikipedia.org/wiki/List_of_ISO_639_language_codes) code, its name in the
   language itself, and whether it is written in Latin letters.

   ```ts
   export const DRAFT_LANGUAGES = [
       { code: 'pl', name: 'Polski', latinScript: true }
   ] as const satisfies readonly Language[];
   ```

2. Copy `locales/de.ts` to `locales/<code>.ts` and change `./de/` to `./<code>/` in it. In
   `i18n/index.ts`, register it inside the block for drafts, beside Polish:

   ```ts
   if (import.meta.env.VITE_DRAFT_LANGUAGES === '1') {
       registerLocaleWithRetry('pl', () => import('./locales/pl'));
       registerLocaleWithRetry('<code>', () => import('./locales/<code>'));
   }
   ```

   Then add its plural forms to `REQUIRED_FORMS` in `locales.plurals.test.ts` (see
   [Plurals](#plurals)).
3. Create `locales/<code>/` and copy in the English files you are going to translate. Start with
   the ones a person sees first: `nav.json`, `common.json`, `dashboard.json`, `events.json`,
   `detection.json`.
4. Translate the values and leave the keys alone. **Delete any key you have not translated yet**
   rather than leaving the English text or an empty string: the app then shows English for it, and
   the checks can tell what is still to do.
5. Record the form of address you chose in section 3 of the glossary (see below).
6. Run the checks and look at the result in the app, then open a pull request.

## Writing the translation

**Follow the glossary.** [`docs/standards/glossary.md`](../standards/glossary.md) names each thing
once (a visit, a capture, a record, Unknown bird, Health, Explorer) and says how sentences are
written. Translate the meaning it describes, not the English word, and then use your word for it
everywhere. The parts that matter most:

- **One form of address** in every string. Section 3 of the glossary lists it per language (German
  uses the formal "Sie"). For a new language, choose the form software in your language normally
  uses, add a row for it to that table in the same pull request, and keep to it.
- **An error says the cause and the next step.** Not "Something went wrong".
- **Sentence case** for labels, headings and buttons, where your language has letter case.
- **No em dashes** (U+2014). Use a comma, a colon or a full stop.
- A number and its unit are joined by a no-break space (U+00A0): `955 MB`.

**Keep the placeholders.** Text in braces is filled in by the app. Keep each name exactly as it is
and move it to where your sentence needs it:

```json
"English": "Changing to {language}…"
"Polski":  "Przełączanie na {language}…"
```

Do not translate product names (YA-WAMF, Frigate, BirdNET-Go, eBird, iNaturalist) or anything that
looks like code, a file name or an address.

### Plurals

A count chooses its word with an ICU plural. Keep the outer structure and the `#`, which becomes the
number, and write every form your language has:

```json
"English": "{count, plural, one {# visit} other {# visits}}"
"Polski":  "{count, plural, one {# wizyta} few {# wizyty} many {# wizyt} other {# wizyty}}"
```

The forms are the [CLDR plural categories](https://www.unicode.org/cldr/charts/latest/supplemental/language_plural_rules.html)
of the language: English has `one` and `other`; Polish and Russian have `one`, `few`, `many` and
`other`; Japanese and Chinese have only `other`. `=0` and `=1` may be added for an exact number.
The checks fail a plural that lacks a form the language needs.

Dates and times are not translated here. The app formats them for the reader's browser and their
chosen date and clock format.

## Check your work

From `apps/ui/`:

```bash
npm install
npx vitest run src/lib/i18n     # the translation checks, a few seconds
npm test                        # everything, before you open the pull request
```

For a draft the checks hold that:

- every file and key exists in English (a misspelt key is reported by name);
- each string has the same placeholders as English and is valid ICU, with every plural form;
- nothing breaks the copy lint: no em dash, no vague or raw error, no word the glossary replaces.
  A new language starts with no allowance, so reword what it reports.

Missing keys are not an error in a draft.

## See it in the app

Start the app with drafts offered, pointed at a running YA-WAMF:

```bash
cd apps/ui
VITE_DRAFT_LANGUAGES=1 VITE_BACKEND_PROXY_TARGET=http://<your-yawamf-address> npm run dev
```

Open `http://localhost:3000`. The language pickers (the sidebar, **Settings → Display → Appearance**
and, before setup is finished, the first screen of the setup wizard) now list your language marked
"(draft)". Choose it and walk through the
pages: strings you have not translated show in English, and long words that do not fit are easiest
to find at a narrow window width. Without `VITE_DRAFT_LANGUAGES=1` the draft is not offered and is
not built into the app: `npm run build` fails if any of a draft, even its name, would reach the
released app.

## Open the pull request

Branch from `dev` and open the pull request into `dev` (see [Contributing](../../CONTRIBUTING.md)).
Say which files you translated and what is left. A draft pull request needs only the files under
`locales/<code>/` (and the glossary row, in the first one). The pull request that publishes the
language adds one changelog fragment under `changelog.d/`. Partial work is welcome.

## Publishing a finished language

When every key is translated, a maintainer or the translator moves the language's entry from
`DRAFT_LANGUAGES` to `LANGUAGES` in `languages.ts` and moves its line in `i18n/index.ts` out of the
block for drafts. `npm test` then holds it to the full standard and names each thing left
to do:

- every English key is present (`languages.test.ts`, `locales.audit.test.ts`);
- strings still identical to English are either translated or accepted as names in
  `locales.identical-baseline.json`;
- sentence case is checked, or the language is listed as exempt with the reason
  (`locales.editorial-quality.test.ts`);
- the language-specific examples and terms some tests carry are added
  (`copy-lint.test.ts`, `outbound-disclosures.test.ts`, `locales.fallback.test.ts`,
  `locales.settings-data.test.ts`);
- the server answers in the language: its code in `SUPPORTED_LANGUAGES` in
  `backend/app/utils/language.py` and a `backend/locales/<code>.json` with the keys of
  `backend/locales/en.json` (about 100 short strings: error messages and notification text).

## Bird names and notifications

- **Bird names** come from the server in the language of the page, for the languages its species
  catalogue holds. The catalogue is built from the IOC World Bird List by
  `backend/scripts/build_species_reference.py`, which reads the languages in its `LOCALE_COLUMNS`.
  Adding one means rebuilding and re-pinning that reference, which is a maintainer task. Until
  then the page shows English bird names beside translated labels.
- **Notifications** are written by the server from `backend/locales/<code>.json`. The notification
  language picker lists published languages only.
- **Home Assistant.** The integration has its own strings in
  `custom_components/yawamf/translations/en.json`. Home Assistant reads a `<code>.json` beside it
  for its own language setting; it is separate from the web app and optional.
