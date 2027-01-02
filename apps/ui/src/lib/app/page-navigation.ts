/** How a page asks the app to open another one. */
export interface PageNavigation {
    replace?: boolean;
    /** The address this page should have when Back returns to it, such as one that opens its record again. */
    returnTo?: string;
}

export type NavigateTo = (path: string, opts?: PageNavigation) => void;
