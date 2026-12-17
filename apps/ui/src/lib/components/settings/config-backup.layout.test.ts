import { describe, expect, it } from 'vitest';
import dataSettingsSource from './DataSettings.svelte?raw';
import settingsPageSource from '../../pages/Settings.svelte?raw';
import enSettings from '../../i18n/locales/en/settings.json';

describe('configuration backup UI and post-import flow', () => {
    it('explains settings-only scope and lists excluded user data in DataSettings', () => {
        expect(dataSettingsSource).toContain('data-config-backup-scope');
        expect(dataSettingsSource).toContain("settings.data.config_backup_scope_note");
        const scope = enSettings.data.config_backup_scope_note;
        expect(scope).toContain('/config/config.json');
        expect(scope).toContain('speciesid.db');
        expect(scope).toContain('species_catalog.db');
        expect(scope).toContain('/config/archive');
        expect(scope).toContain('OAuth');
        expect(scope).toContain('avatar');
    });

    it('offers both full export and export without secrets', () => {
        expect(dataSettingsSource).toContain('data-config-backup-export');
        expect(dataSettingsSource).toContain('data-config-backup-export-redacted');
        expect(dataSettingsSource).toContain('handleExportConfigBackup(true)');
        expect(dataSettingsSource).toContain('handleExportConfigBackup(false)');
    });

    it('surfaces post-import warnings, restart-required fields, and env-overridden fields', () => {
        expect(dataSettingsSource).toContain('data-config-backup-import-notes');
        expect(dataSettingsSource).toContain('configImportFeedback.warnings');
        expect(dataSettingsSource).toContain('configImportFeedback.restart_required_fields');
        expect(dataSettingsSource).toContain('configImportFeedback.env_overridden_fields');
    });

    it('clears drafts and avoids duplicate GET /api/settings after import while handling reauth cleanly', () => {
        const importStart = settingsPageSource.indexOf('async function handleImportConfigBackup');
        const importEnd = settingsPageSource.indexOf('function startBackfillPolling');
        const handler = settingsPageSource.slice(importStart, importEnd);

        expect(handler).toContain('fieldErrors = []');
        expect(handler).toContain('saveProblem = null');
        expect(handler).toContain('forgetKeptDraft()');
        expect(handler).not.toContain('settingsStore.load()');
        expect(handler).toContain('result.reauth_required');
        expect(handler).toContain('authStore.loadStatus()');
        expect(handler).toContain('loadMaintenanceStats()');
        expect(handler).toContain('loadCacheStats()');
        expect(handler).toContain('loadClassifierStatus()');
        expect(handler).toContain('refreshError.status === 401');
        expect(handler).toContain('config_backup_imported_reauth');
    });

    it('treats classification section imports as potential secondary_model_id changes over SSE', () => {
        const sseStart = settingsPageSource.indexOf('onMount(() => subscribeSettingsChanged');
        const sseBlock = settingsPageSource.slice(sseStart, sseStart + 450);
        expect(sseBlock).toContain("changedFields.includes('secondary_model_id')");
        expect(sseBlock).toContain("changedFields.includes('classification')");
    });
});
