import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('./core', () => ({ API_BASE: '/api', apiFetch: vi.fn(), handleResponse: vi.fn() }));
import { apiFetch, handleResponse } from './core';
import { SettingsSaveRejected, exportConfigBackup, importConfigBackup, subscribeSettingsUpdates, updateSettings } from './settings';

describe('local confirmed settings updates', () => {
    beforeEach(() => {
        vi.mocked(apiFetch).mockResolvedValue(new Response('{}'));
        vi.mocked(handleResponse).mockReset();
        vi.mocked(handleResponse).mockResolvedValue({ status: 'updated' });
    });

    it('notifies subscribers only after a settings write succeeds and unsubscribes cleanly', async () => {
        const listener = vi.fn();
        const unsubscribe = subscribeSettingsUpdates(listener);
        await updateSettings({ cameras: ['feeder'] });
        expect(listener).toHaveBeenCalledExactlyOnceWith({ cameras: ['feeder'] });
        unsubscribe();
        await updateSettings({ cameras: ['nestbox'] });
        expect(listener).toHaveBeenCalledTimes(1);
    });

    it('does not publish failed writes as saved configuration', async () => {
        const listener = vi.fn();
        const unsubscribe = subscribeSettingsUpdates(listener);
        vi.mocked(handleResponse).mockRejectedValueOnce(new Error('Read-only config volume'));
        await expect(updateSettings({ location_latitude: 12.5, location_longitude: -45.25 })).rejects.toThrow('Read-only config volume');
        expect(listener).not.toHaveBeenCalled();
        unsubscribe();
    });

    it('names the refused fields of a rejected save and publishes nothing', async () => {
        const listener = vi.fn();
        const unsubscribe = subscribeSettingsUpdates(listener);
        vi.mocked(apiFetch).mockResolvedValueOnce(new Response(JSON.stringify({
            detail: [{ type: 'less_than_equal', loc: ['body', 'mqtt_port'], msg: 'Input should be less than or equal to 65535', ctx: { le: 65535 } }]
        }), { status: 422, headers: { 'content-type': 'application/json' } }));
        const failure = await updateSettings({ mqtt_port: 70000 }).catch((error: unknown) => error);
        expect(failure).toBeInstanceOf(SettingsSaveRejected);
        expect((failure as SettingsSaveRejected).fieldErrors).toEqual([
            expect.objectContaining({ field: 'mqtt_port', key: 'settings.field_errors.too_large', values: { limit: 65535 } })
        ]);
        expect(handleResponse).not.toHaveBeenCalled();
        expect(listener).not.toHaveBeenCalled();
        unsubscribe();
    });

    it('does not report a persisted write as failed when a subscriber fails', async () => {
        const log = vi.spyOn(console, 'error').mockImplementation(() => {});
        const unsubscribe = subscribeSettingsUpdates(() => { throw new Error('View failed'); });
        await expect(updateSettings({ telemetry_enabled: false })).resolves.toEqual({ status: 'updated' });
        expect(log).toHaveBeenCalledWith('Failed to reconcile saved settings');
        unsubscribe();
        log.mockRestore();
    });
});

describe('config backup export and import api', () => {
    beforeEach(() => {
        vi.mocked(apiFetch).mockReset();
        vi.mocked(handleResponse).mockReset();
    });

    it('exports full config backup by default and redacted backup when includeSecrets is false', async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce(new Response('{"includes_secrets":true}', {
            status: 200,
            headers: { 'Content-Disposition': 'attachment; filename="yawamf-config-backup-20261217.json"' }
        }));
        const full = await exportConfigBackup();
        expect(apiFetch).toHaveBeenCalledWith('/api/settings/export');
        expect(full.filename).toBe('yawamf-config-backup-20261217.json');

        vi.mocked(apiFetch).mockResolvedValueOnce(new Response('{"includes_secrets":false}', {
            status: 200,
            headers: { 'Content-Disposition': 'attachment; filename="yawamf-config-backup-20261217-redacted.json"' }
        }));
        const redacted = await exportConfigBackup({ includeSecrets: false });
        expect(apiFetch).toHaveBeenCalledWith('/api/settings/export?include_secrets=false');
        expect(redacted.filename).toBe('yawamf-config-backup-20261217-redacted.json');
    });

    it('uses a redacted fallback filename when Content-Disposition is absent', async () => {
        vi.mocked(apiFetch).mockResolvedValueOnce(new Response('{}', { status: 200 }));
        const redacted = await exportConfigBackup({ includeSecrets: false });
        expect(redacted.filename).toBe('yawamf-config-backup-redacted.json');
    });

    it('returns extended import response fields including reauth, warnings, restart and env overrides', async () => {
        const expected = {
            status: 'imported' as const,
            changed_fields: ['auth', 'classification'],
            reauth_required: true,
            restart_required_fields: ['system.trusted_proxy_hosts'],
            env_overridden_fields: ['frigate.frigate_url'],
            warnings: ["Inference provider 'cuda' fell back to 'auto'."]
        };
        vi.mocked(apiFetch).mockResolvedValueOnce(new Response(JSON.stringify(expected), { status: 200 }));
        vi.mocked(handleResponse).mockResolvedValueOnce(expected);

        const result = await importConfigBackup({ format: 'yawamf.config.backup', config: {} });
        expect(result).toEqual(expected);
    });
});
