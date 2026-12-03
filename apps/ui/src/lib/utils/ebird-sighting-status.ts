/**
 * What eBird's two flags on a report allow the card to say (#1173).
 *
 * - `valid`: eBird accepted the report, by a reviewer or by its filters.
 * - `pending`: not valid yet and not reviewed yet, so eBird's reviewers may still accept or reject it.
 * - `not_confirmed`: a reviewer looked at it and did not confirm it.
 * - `unconfirmed`: not valid, and eBird did not say whether anyone reviewed it.
 * - `unknown`: eBird did not say whether it is valid, so the card claims nothing.
 */
export type EbirdSightingStatus = 'valid' | 'pending' | 'not_confirmed' | 'unconfirmed' | 'unknown';

interface EbirdFlags {
    obs_valid?: boolean | null;
    obs_reviewed?: boolean | null;
}

export function ebirdSightingStatus({ obs_valid, obs_reviewed }: EbirdFlags): EbirdSightingStatus {
    if (obs_valid === true) return 'valid';
    if (obs_valid !== false) return 'unknown';
    if (obs_reviewed === false) return 'pending';
    if (obs_reviewed === true) return 'not_confirmed';
    return 'unconfirmed';
}

/** Each status's i18n key and English fallback; `unknown` has no words, as it makes no claim. */
const LABELS: Readonly<Record<EbirdSightingStatus, readonly [string, string] | null>> = {
    valid: ['species_detail.valid_observation', 'Valid observation'],
    pending: ['species_detail.ebird_status_pending', 'Unconfirmed, not reviewed yet'],
    not_confirmed: ['species_detail.ebird_status_not_confirmed', 'Not confirmed by eBird reviewers'],
    unconfirmed: ['species_detail.ebird_status_unconfirmed', 'Unconfirmed'],
    unknown: null
};

/** The words for a status, the same in the list, on a chip and on a map pin; null for `unknown`. */
export function ebirdStatusLabel(
    status: EbirdSightingStatus,
    translate: (key: string, options: { default: string }) => string
): string | null {
    const label = LABELS[status];
    return label ? translate(label[0], { default: label[1] }) : null;
}
