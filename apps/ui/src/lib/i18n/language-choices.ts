import { LANGUAGES, languagesOffered } from './languages';

/**
 * The languages the pickers offer. A draft is added only when the app is started or built with
 * `VITE_DRAFT_LANGUAGES=1`, which is how a translator sees their work. Vite writes the value in at
 * build time and the condition is written out here so the bundler can drop the drafts; an ordinary
 * build that still carries one fails (`vite.config.ts`).
 */
export const LANGUAGE_CHOICES = import.meta.env.VITE_DRAFT_LANGUAGES === '1' ? languagesOffered(true) : LANGUAGES;
