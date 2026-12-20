<script lang="ts">
    import { _, locale } from 'svelte-i18n';
    import type { CaptureDiagnosticLog, CaptureDiagnosticStep } from '../../api/capture-diagnostics';
    import { isKeyStep, orderSteps, stepOffsetMs, stepTone } from '../../utils/capture-diagnostics-format';
    import { formatDateTime, formatTime } from '../../utils/datetime';
    import Disclosure from '../ui/Disclosure.svelte';
    import Segmented from '../ui/Segmented.svelte';
    import StateBlock from '../ui/StateBlock.svelte';
    import StatusChip from '../ui/StatusChip.svelte';
    import StatusIcon from '../ui/StatusIcon.svelte';
    import { TONE_INK } from '../ui/tone';
    import CaptureDiagnosticData from './CaptureDiagnosticData.svelte';
    import { durationWords, stageWords, statusWords } from './diagnostic-log-words';

    /**
     * What happened to one capture, in order: the result in a short strip, then every step with its
     * stage, its outcome in words and how long after the first step it came.
     */
    let { log }: { log: CaptureDiagnosticLog } = $props();

    type Shown = 'all' | 'key';
    const HOUR_MS = 3_600_000;

    let shown = $state<Shown>('all');

    const steps = $derived(orderSteps(log.steps));
    const keySteps = $derived(steps.filter(isKeyStep));
    const visible = $derived(shown === 'key' ? keySteps : steps);

    const facts = $derived.by((): Array<[label: string, value: string]> => {
        const { summary } = log;
        const kept = (present: boolean): string =>
            present ? $_('common.available', { default: 'Available' }) : $_('common.not_available', { default: 'Not available' });
        const score = typeof summary.score === 'number'
            ? new Intl.NumberFormat($locale ?? undefined, { style: 'percent', maximumFractionDigits: 1 }).format(summary.score)
            : '';
        const rows: Array<[string, string]> = [
            [$_('capture_diagnostics.fact.camera', { default: 'Camera' }), summary.camera],
            [$_('capture_diagnostics.fact.observed', { default: 'Captured' }), formatDateTime(summary.observed_at)],
            [$_('capture_diagnostics.fact.outcome', { default: 'Outcome' }), summary.outcome],
            [$_('capture_diagnostics.fact.name', { default: 'Saved as' }), summary.display_name ?? summary.scientific_name ?? ''],
            [$_('capture_diagnostics.fact.score', { default: 'Score' }), score],
            [$_('capture_diagnostics.fact.model', { default: 'Model' }), [summary.model_id, summary.provider].filter(Boolean).join(' · ')],
            [$_('capture_diagnostics.fact.source', { default: 'Came from' }), summary.source_kind ?? ''],
            [$_('capture_diagnostics.fact.photo', { default: 'Photo' }), kept(summary.has_snapshot)],
            [$_('capture_diagnostics.fact.clip', { default: 'Clip' }), kept(summary.has_clip)],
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
    <dl class="card-base grid grid-cols-2 gap-x-4 gap-y-3 p-4 sm:grid-cols-3 lg:grid-cols-4" data-diagnostic-summary>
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
            cause={$_('capture_diagnostics.steps_empty', { default: 'Nothing was written down while this capture was processed. Evidence shows what was saved with it.' })}
        />
    {:else}
        {#if steps.length > 1}
            <Segmented
                value={shown}
                onchange={(next) => (shown = next)}
                width="content"
                size="sm"
                label={$_('capture_diagnostics.filter.label', { default: 'Steps shown' })}
                options={[
                    { value: 'all', label: $_('capture_diagnostics.filter.all', { default: 'All steps ({total})', values: { total: steps.length } }) },
                    { value: 'key', label: $_('capture_diagnostics.filter.key', { default: 'Issues and decisions ({total})', values: { total: keySteps.length } }) }
                ]}
                data-diagnostic-filter
            />
        {/if}
        {#if visible.length === 0}
            <StateBlock variant="inline" state="empty" cause={$_('capture_diagnostics.filter.none', { default: 'No step failed, used a fallback or was held back, and no decision was recorded.' })} />
        {:else}
            <ol data-diagnostic-steps>
                {#each visible as step, index (step)}
                    {@const tone = stepTone(step.status)}
                    {@const time = when(step)}
                    {@const took = durationWords(step.duration_ms, $locale, $_)}
                    <li class="flex gap-3" data-diagnostic-step={step.stage} data-diagnostic-step-status={step.status}>
                        <!-- The rail: the outcome's own shape, and a line on to the next step. -->
                        <div class="flex shrink-0 flex-col items-center pt-1" aria-hidden="true">
                            <span class={TONE_INK[tone]}><StatusIcon {tone} /></span>
                            {#if index < visible.length - 1}<span class="mt-1 w-px grow bg-line"></span>{/if}
                        </div>
                        <div class="min-w-0 flex-1 pb-6">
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
    {/if}
</div>
