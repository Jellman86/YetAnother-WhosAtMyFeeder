/** A species blocked from an open record, and where its Undo stands (#1309). */
export interface RecordBlock {
    readonly eventId: string;
    /** The species as the line names it, in the reader's naming. */
    readonly species: string;
    /** Null once it was used, or when the server gave none. */
    readonly undoToken: string | null;
    readonly undo: 'ready' | 'working' | 'undone' | 'failed' | 'refused';
    /** Why the server refused the undo, in its own translated words. */
    readonly refusal?: string;
}
