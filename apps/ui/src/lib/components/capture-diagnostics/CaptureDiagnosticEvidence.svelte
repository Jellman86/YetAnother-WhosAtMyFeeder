<script lang="ts">
    import { _ } from 'svelte-i18n';
    import { splitDiagnosticData } from '../../utils/capture-diagnostics-format';
    import Disclosure from '../ui/Disclosure.svelte';
    import StateBlock from '../ui/StateBlock.svelte';
    import CaptureDiagnosticData from './CaptureDiagnosticData.svelte';
    import { evidenceWords } from './diagnostic-log-words';

    /** What each part of the system saved about the capture, one folded card per part. */
    let { evidence }: { evidence: Record<string, unknown> } = $props();

    const sections = $derived(
        Object.entries(evidence).map(([name, data]) => {
            const { facts, nested } = splitDiagnosticData(data);
            return { name, data, empty: facts.length === 0 && nested === null };
        })
    );
</script>

{#if sections.length === 0}
    <StateBlock state="empty" cause={$_('capture_diagnostics.evidence_empty', { default: 'No evidence was saved with this capture.' })} />
{:else}
    <ul class="space-y-3">
        {#each sections as section, index (section.name)}
            <li class="card-base px-3 py-2" data-diagnostic-evidence={section.name}>
                {#if section.empty}
                    <p class="px-1 text-xs font-semibold text-muted">{evidenceWords(section.name, $_)}</p>
                    <p class="px-1 pt-1 text-sm text-muted">{$_('capture_diagnostics.evidence_section_empty', { default: 'Nothing was saved here.' })}</p>
                {:else}
                    <Disclosure label={evidenceWords(section.name, $_)} open={index === 0}>
                        <div class="px-1 pb-1"><CaptureDiagnosticData data={section.data} /></div>
                    </Disclosure>
                {/if}
            </li>
        {/each}
    </ul>
{/if}
