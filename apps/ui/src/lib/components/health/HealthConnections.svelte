<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { ServiceConnections } from '../../api/diagnostics';
    import { connectionCauseMessage } from '../../api/error-message';
    import { asNumber, asText, type HealthTree } from '../../health/health-tree';
    import { frigateCardStatus, mqttCardStatus } from '../../utils/connection-health';
    import { formatDateTime } from '../../utils/datetime';
    import { STATUS_TONE, statusLabelKey, statusTone } from '../../utils/status-tone';
    import StatusChip from '../ui/StatusChip.svelte';

    /**
     * The two connections everything else depends on, always in view under the verdict: whether
     * each is up, since when, why not when it is down, and the broker's load.
     */
    interface Props {
        connections: ServiceConnections | null;
        health: HealthTree | null;
    }

    let { connections, health }: Props = $props();

    const mqttStatus = $derived(mqttCardStatus(connections, asText(health?.mqtt?.pressure_level, 'unknown')));
    const frigateStatus = $derived(frigateCardStatus(connections));

    function statusLabel(value: string): string {
        const key = statusLabelKey(value);
        return key ? $_(key, { default: value }) : value.trim();
    }

    function at(value: string | null | undefined): string {
        const parsed = value ? Date.parse(value) : Number.NaN;
        return Number.isFinite(parsed) ? formatDateTime(parsed) : $_('common.unknown', { default: 'unknown' });
    }

    function mqttLoadSummary(): string {
        const mqtt = health?.mqtt ?? {};
        const pressure = asText(mqtt.pressure_level, 'unknown').toLowerCase();
        if (pressure === 'critical' || pressure === 'high') {
            return $_('jobs.errors_mqtt_pressure', {
                values: { pressure, inFlight: asNumber(mqtt.in_flight).toLocaleString(), capacity: asNumber(mqtt.in_flight_capacity).toLocaleString() },
                default: 'The MQTT connection is under {pressure} load: {inFlight} of {capacity} messages being handled.'
            });
        }
        const reconnects = asNumber(mqtt.topic_liveness_reconnects);
        return reconnects > 0
            ? $_('jobs.errors_mqtt_reconnected', { values: { count: reconnects }, default: 'MQTT is working again after {count, plural, one {# reconnect} other {# reconnects}}.' })
            : $_('jobs.errors_mqtt_ok', { default: 'Messages are handled as they arrive.' });
    }

    function mqttSummary(): string {
        if (!connections) return $_('jobs.errors_connections_unread', { default: 'The connection could not be read. Refresh to try again.' });
        const link = connections.mqtt;
        const server = `${link.server}:${link.port}`;
        if (link.state === 'disconnected') {
            return $_('jobs.errors_mqtt_disconnected', { values: { server, at: at(link.last_attempt_at) }, default: 'Not connected to {server}. Last tried {at}; it keeps retrying.' });
        }
        if (link.state === 'connecting') return $_('jobs.errors_mqtt_connecting', { values: { server }, default: 'Connecting to {server}.' });
        if (link.state === 'not_configured') return $_('jobs.errors_problem.mqtt_not_configured', { default: 'No MQTT broker is set, so no visits can be recorded.' });
        if (link.state === 'stopped') return $_('jobs.errors_problem.mqtt_stopped', { default: 'The MQTT service is not running, so no new visits can be recorded.' });
        const connected = $_('jobs.errors_mqtt_connected', { values: { server, at: at(link.connected_since) }, default: 'Connected to {server} since {at}.' });
        return `${connected} ${mqttLoadSummary()}`;
    }

    /** The broker's last failure in words, from its cause code; its own text stays for the details. */
    function mqttFailureCause(): string | null {
        const link = connections?.mqtt;
        if (!link || link.state !== 'disconnected' || !link.last_error) return null;
        const worded = link.last_error_cause ? connectionCauseMessage(link.last_error_cause, 'mqtt', `${link.server}:${link.port}`) : null;
        return worded ?? $_('jobs.errors_mqtt_cause_unknown', { default: 'The broker client gave a reason YA-WAMF does not recognise. It is shown under Technical details.' });
    }

    function frigateFailure(kind: string | null | undefined): string {
        switch (kind) {
            case 'timeout':
                return $_('jobs.errors_frigate_failure.timeout', { default: 'it took too long to answer' });
            case 'unauthorized':
                return $_('jobs.errors_frigate_failure.unauthorized', { default: 'it refused the access token' });
            case 'server_error':
                return $_('jobs.errors_frigate_failure.server_error', { default: 'it reported an error of its own' });
            default:
                return $_('jobs.errors_frigate_failure.connection', { default: 'the address could not be reached' });
        }
    }

    function frigateSummary(): string {
        if (!connections) return $_('jobs.errors_connections_unread', { default: 'The connection could not be read. Refresh to try again.' });
        const frigate = connections.frigate;
        if (frigate.state === 'unreachable') {
            return $_('jobs.errors_frigate_unreachable', { values: { url: frigate.url, at: at(frigate.checked_at), reason: frigateFailure(frigate.last_failure) }, default: 'Frigate at {url} did not answer at {at}: {reason}.' });
        }
        if (frigate.state === 'reachable') {
            return $_('jobs.errors_frigate_reachable', { values: { url: frigate.url, at: at(frigate.checked_at) }, default: 'Frigate at {url} answered at {at}.' });
        }
        return $_('jobs.errors_frigate_unchecked', { values: { url: frigate.url }, default: 'Frigate at {url} has not been asked anything since this instance started.' });
    }

    function frigateAvailability(): string | null {
        const availability = connections?.frigate.availability;
        if (availability === 'online') return $_('jobs.errors_frigate_announced_online', { default: 'Frigate announces itself online over MQTT.' });
        if (availability === 'offline') return $_('jobs.errors_frigate_announced_offline', { default: 'Frigate announces itself offline over MQTT.' });
        return null;
    }
</script>

{#snippet head(title: string, status: string)}
    <div class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h4 class="text-sm font-bold text-strong">{title}</h4>
        <StatusChip tone={STATUS_TONE[statusTone(status)]} label={statusLabel(status)} title={status} class="shrink-0" />
    </div>
{/snippet}

<section class="border-t border-line-soft pt-3.5" aria-labelledby="health-connections-title" data-health-connections>
    <h4 id="health-connections-title" class="eyebrow text-ink">{$_('health.system.connections_title', { default: 'Connections' })}</h4>
    <ul class="mt-1 divide-y divide-line-soft">
        <li class="py-3" data-health-card="mqtt" data-health-card-status={mqttStatus}>
            {@render head('MQTT', mqttStatus)}
            <p class="mt-1 max-w-prose wrap-break-word text-sm text-ink">{mqttSummary()}</p>
            {#if mqttFailureCause()}
                <p class="mt-1 max-w-prose wrap-break-word text-sm text-ink" data-health-mqtt-cause>{mqttFailureCause()}</p>
                <details class="group mt-1">
                    <summary class="flex min-h-11 cursor-pointer items-center gap-1.5 text-xs font-semibold text-ink focus-ring">
                        <svg class="h-3.5 w-3.5 shrink-0 transition-transform duration-200 group-open:rotate-90" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="m8 5 5 5-5 5" /></svg>
                        {$_('common.technical_details', { default: 'Technical details' })}
                    </summary>
                    <p class="pb-1 font-mono text-xs wrap-anywhere text-ink">{connections?.mqtt.last_error ?? ''}</p>
                </details>
            {/if}
            {#if health}
                <dl class="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-3" data-health-mqtt-load>
                    <div class="min-w-0">
                        <dt class="wrap-break-word text-muted">{$_('jobs.errors_metric_handling', { default: 'Messages being handled' })}</dt>
                        <dd class="wrap-break-word font-semibold tabular-nums text-strong">{$_('jobs.errors_metric_of', { values: { count: asNumber(health.mqtt?.in_flight).toLocaleString(), total: asNumber(health.mqtt?.in_flight_capacity).toLocaleString() }, default: '{count} of {total}' })}</dd>
                    </div>
                    <div class="min-w-0">
                        <dt class="wrap-break-word text-muted">{$_('jobs.errors_metric_reconnects', { default: 'Reconnects' })}</dt>
                        <dd class="wrap-break-word font-semibold tabular-nums text-strong">{asNumber(health.mqtt?.topic_liveness_reconnects).toLocaleString()}</dd>
                    </div>
                    <div class="min-w-0">
                        <dt class="wrap-break-word text-muted">{$_('jobs.errors_metric_last_reconnect', { default: 'Last reconnect reason' })}</dt>
                        <dd class="wrap-break-word font-semibold text-strong">{asText(health.mqtt?.last_reconnect_reason, $_('jobs.errors_no_reconnect_reason', { default: 'None recorded' }))}</dd>
                    </div>
                </dl>
            {/if}
        </li>
        <li class="py-3" data-health-card="frigate" data-health-card-status={frigateStatus}>
            {@render head($_('jobs.errors_card_frigate', { default: 'Frigate' }), frigateStatus)}
            <p class="mt-1 max-w-prose wrap-break-word text-sm text-ink">{frigateSummary()}</p>
            {#if frigateAvailability()}
                <p class="mt-1 max-w-prose text-sm text-ink">{frigateAvailability()}</p>
            {/if}
        </li>
    </ul>
</section>
