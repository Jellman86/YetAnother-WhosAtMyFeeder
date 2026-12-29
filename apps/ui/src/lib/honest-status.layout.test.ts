import { describe, expect, it } from 'vitest';
import appSource from '../App.svelte?raw';
import dashboardSource from './pages/Dashboard.svelte?raw';
import eventsSource from './pages/Events.svelte?raw';
import healthSource from './pages/Health.svelte?raw';
import healthConnectionsSource from './components/health/HealthConnections.svelte?raw';

describe('status the shell only claims once measured', () => {
    it('feeds the live tile and the day bar from the page stream and the measured connections', () => {
        expect(appSource).toContain('feed={liveFeedState(detectionsStore.connected, serviceConnectionsStore.connections)}');
        expect(dashboardSource).toContain('feed={liveFeedState(detectionsStore.connected, serviceConnectionsStore.connections)}');
    });

    it('reads the connections for owners only, and forgets them when access changes', () => {
        expect(appSource).toContain('if (authStore.showSettings) untrack(() => systemStatusStore.start());');
        // A change the server announced arrives with the status push it causes, never as an old reading.
        expect(appSource).toContain('serviceConnectionsStore.ingest(snapshot.connections);');
        expect(appSource.match(/serviceConnectionsStore\.clear\(\)/g)?.length).toBe(2);
    });

    it('bases the Health verdict on the measured connections and the problems open now', () => {
        expect(healthSource).toContain('healthPageVerdict(overallStatus, connections, problems.length + others.length)');
        expect(healthConnectionsSource).toContain('data-health-card="frigate"');
        expect(healthSource).not.toContain('workspace');
    });

    it('makes every owner Explorer read wait for a successful settings read', () => {
        const load = eventsSource.indexOf('async function loadEvents()');
        // The settings store decides whether settings are known; the Explorer asks it and stops when they are not.
        const guard = eventsSource.indexOf('const settingsKnown = await settingsStore.read().then(() => true, () => false);', load);
        const firstRequest = eventsSource.indexOf('fetchGardenVisits({', load);
        expect(guard).toBeGreaterThan(load);
        expect(guard).toBeLessThan(firstRequest);
        expect(eventsSource).toContain("events.settings_unavailable");
    });
});
