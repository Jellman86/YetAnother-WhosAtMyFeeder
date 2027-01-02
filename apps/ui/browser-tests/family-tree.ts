import { mount } from 'svelte';
import { i18nReady, setAppLocale } from '../src/lib/i18n';
import { authStore } from '../src/lib/stores/auth.svelte';
import { themeStore } from '../src/lib/stores/theme.svelte';
import TaxonomyLineage from '../src/lib/components/TaxonomyLineage.svelte';
import '../src/app.css';

await i18nReady;
authStore.statusLoaded = true;
authStore.statusHealthy = true;
authStore.authRequired = false;
const params = new URLSearchParams(location.search);
const lang = params.get('lang');
if (lang) await setAppLocale(lang);
// ?style=scientific or ?style=hobbyist stands in for the reader's Bird Naming Style.
authStore.displayCommonNames = params.get('style') !== 'scientific';
authStore.scientificNamePrimary = params.get('style') === 'hobbyist';

document.getElementById('toggle-theme')?.addEventListener('click', () => themeStore.toggle());
const target = document.getElementById('app');
if (!target) throw new Error('Missing family tree fixture mount');
// ?in=dialog stands in for the record a ladder sits in, which its cards must not leave.
if (params.get('in') === 'dialog') {
    target.setAttribute('role', 'dialog');
    target.setAttribute('aria-label', 'Record');
    target.className = 'fixed inset-x-64 inset-y-8 overflow-y-auto border border-line bg-surface p-4';
}
// ?common= is the common name the record's heading gives the species.
const taxonIdParam = params.get('taxonId');
const taxonId = taxonIdParam && /^\d+$/.test(taxonIdParam) ? Number(taxonIdParam) : null;
mount(TaxonomyLineage, {
    target,
    props: {
        scientificName: params.get('name') ?? 'Prunella modularis',
        taxonId,
        rank: params.get('rank'),
        commonName: params.get('common'),
        subject: params.get('subject') === 'animal' ? 'animal' : 'bird'
    }
});
