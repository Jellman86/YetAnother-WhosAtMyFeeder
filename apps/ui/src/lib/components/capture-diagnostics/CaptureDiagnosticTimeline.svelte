<script lang="ts">
    import { _, locale } from 'svelte-i18n';
    import type { CaptureDiagnosticLog, CaptureDiagnosticStep } from '../../api/capture-diagnostics';
    import { orderSteps, stepOffsetMs, stepTone } from '../../utils/capture-diagnostics-format';
    import { formatDateTime, formatTime } from '../../utils/datetime';
    import Disclosure from '../ui/Disclosure.svelte';
    import StateBlock from '../ui/StateBlock.svelte';
    import StatusChip from '../ui/StatusChip.svelte';
    import StatusIcon from '../ui/StatusIcon.svelte';
    import { TONE_INK } from '../ui/tone';
    import CaptureDiagnosticData from './CaptureDiagnosticData.svelte';
    import { durationWords, stageWords, statusWords } from './diagnostic-log-words';

    /**
     * What happened to one capture, in order: the key facts in a compact strip, then each step with
     * its stage, outcome, time and optional raw data folded away.
     */
    let { log }: { log: CaptureDiagnosticLog } = $props();

    const HOUR_MS = 3_600_000;

    const steps = $derived(orderSteps(log.steps));

    const facts = $derived.by((): Array<[label: string, value: string]> => {
        const { summary } = log;
        const score = typeof summary.score === 'number'
            ? new Intl.NumberFormat($locale ?? undefined, { style: 'percent', maximumFractionDigits: 1 }).format(summary.score)
            : '';
        const savedAs = [summary.display_name ?? summary.scientific_name ?? '', score].filter(Boolean).join(' · ');
        const rows: Array<[string, string]> = [
            [$_('capture_diagnostics.fact.name', { default: 'Saved as' }), savedAs],
            [$_('capture_diagnostics.fact.outcome', { default: 'Outcome' }), summary.outcome],
            [$_('capture_diagnostics.fact.observed', { default: 'Captured' }), formatDateTime(summary.observed_at)],
            [$_('capture_diagnostics.fact.model', { default: 'Model' }), [summary.model_id, summary.provider].filter(Boolean).join(' · ')],
            [$_('capture_diagnostics.fact.reason', { default: 'Reason' }), summary.decision_reason ?? '']
        ];
        return rows.filter(([, value]) => value !== '');
    });

    /** Seconds matter here, where steps follow each other within one; a step an hour later gives its day. */
    function when(step: CaptureDiagnosticStep): { offset: string | null; clock: string } {
        const ms = stepOffsetMs(step, steps[0]);
        if (ms !== null && ms >= HOUR_MS) return { offset: null, clock: formatDateTime(step.timestamp) };
        const words = durationWords(ms, $locale, $_, 's');
        return {
            offset: words === null ? null : `+${words}`,
            clock: formatTime(step.timestamp, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
        };
    }
</script>

<div class="space-y-5">
    <dl class="card-base grid grid-cols-2 gap-x-4 gap-y-2.5 p-3.5 sm:grid-cols-3" data-diagnostic-summary>
        {#each facts as [label, value] (label)}
            <div class="min-w-0">
                <dt class="text-xs text-muted">{label}</dt>
                <dd class="mt-0.5 text-sm font-semibold wrap-anywhere text-strong">{value}</dd>
            </div>
        {/each}
    </dl>

    {#if steps.length === 0}
        <StateBlock
            state="empty"
            title={$_('capture_diagnostics.steps_empty_title', { default: 'No steps stored' })}
            cause={$_('capture_diagnostics.steps_empty', { default: 'Nothing was written down while this capture was processed. Open Formatted JSON to inspect what was saved.' })}
        />
    {:else}
        <ol data-diagnostic-steps>
            {#each steps as step, index (step)}
                {@const tone = stepTone(step.status)}
                {@const time = when(step)}
                {@const took = durationWords(step.duration_ms, $locale, $_)}
                <li class="flex gap-3" data-diagnostic-step={step.stage} data-diagnostic-step-status={step.status}>
                    <!-- The rail: the outcome's own shape, and a line on to the next step. -->
                    <div class="flex shrink-0 flex-col items-center pt-1" aria-hidden="true">
                        <span class={TONE_INK[tone]}><StatusIcon {tone} /></span>
                        {#if index < steps.length - 1}<span class="mt-1 w-px grow bg-line"></span>{/if}
                    </div>
                    <div class="min-w-0 flex-1 pb-5">
                        <div class="flex flex-wrap items-center gap-x-2 gap-y-1.5 text-xs text-muted">
                            <span class="rounded-full border border-line-soft bg-surface-raised px-2 py-0.5 font-semibold text-ink">{stageWords(step.stage, $_)}</span>
                            <StatusChip {tone} label={statusWords(step.status, $_)} />
                            <time class="tabular-nums" datetime={step.timestamp} title={formatDateTime(step.timestamp)}>
                                {#if time.offset}<span class="font-semibold text-ink">{time.offset}</span>{' '}{/if}{time.clock}
                            </time>
                            {#if took}
                                <span class="rounded-full bg-surface-raised px-2 py-0.5 tabular-nums" title={$_('capture_diagnostics.took', { default: 'Time this step took' })} data-diagnostic-duration>
                                    <span class="sr-only">{$_('capture_diagnostics.took', { default: 'Time this step took' })}: </span>{took}
                                </span>
                            {/if}
                        </div>
                        <h3 class="mt-1.5 text-sm font-semibold wrap-anywhere text-strong">{step.title}</h3>
                        {#if step.summary}<p class="mt-0.5 text-sm wrap-anywhere text-ink">{step.summary}</p>{/if}
                        {#if step.data && Object.keys(step.data).length > 0}
                            <Disclosure label={$_('capture_diagnostics.step_data', { default: 'Data from this step' })} class="mt-1">
                                <CaptureDiagnosticData data={step.data} />
                            </Disclosure>
                        {/if}
                    </div>
                </li>
            {/each}
        </ol>
    {/if}
</div>
