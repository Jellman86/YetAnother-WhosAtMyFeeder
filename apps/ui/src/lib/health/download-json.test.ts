import { describe, expect, it } from 'vitest';
import { timestampedJsonName } from './download-json';

describe('a downloaded JSON file name', () => {
    it('sorts by when the document was made and holds no colon', () => {
        expect(timestampedJsonName('yawamf-system-snapshot', '2026-12-20T09:41:07.512Z')).toBe('yawamf-system-snapshot-2026-12-20-09-41-07.json');
    });

    it('still names a file when the time could not be read', () => {
        expect(timestampedJsonName('yawamf-saved-diagnostics', 'not a time')).toBe('yawamf-saved-diagnostics-1970-01-01-00-00-00.json');
    });
});
