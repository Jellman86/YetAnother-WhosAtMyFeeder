/**
 * Temperature conversion utilities
 *
 * All temperatures are stored in Celsius in the database.
 * These functions handle conversion to user's preferred unit for display.
 */

export type TemperatureUnit = 'celsius' | 'fahrenheit';

/**
 * Convert Celsius to Fahrenheit
 */
function celsiusToFahrenheit(celsius: number): number {
    return (celsius * 9/5) + 32;
}

/**
 * Format temperature for display with conversion if needed
 *
 * @param tempCelsius - Temperature in Celsius (as stored in database)
 * @param preferredUnit - User's preferred temperature unit
 * @returns Formatted temperature string with unit symbol
 */
export function formatTemperature(
    tempCelsius: number | null | undefined,
    preferredUnit: TemperatureUnit = 'celsius'
): string {
    if (tempCelsius === null || tempCelsius === undefined || !Number.isFinite(tempCelsius)) {
        return '';
    }

    const displayValue = preferredUnit === 'fahrenheit' ? celsiusToFahrenheit(tempCelsius) : tempCelsius;
    // Normalize "-0.0" after formatting so negative values near zero never render or compare as "-0.0".
    const raw = displayValue.toFixed(1);
    const formatted = raw === '-0.0' ? '0.0' : raw;
    const suffix = preferredUnit === 'fahrenheit' ? '°F' : '°C';
    return `${formatted}${suffix}`;
}

export interface FormattedTemperatureRange {
    low: string;
    high: string;
}

/**
 * Format the low-to-high temperature span across a set of Celsius readings.
 * Returns null when fewer than two distinct formatted values exist (including single
 * visits and readings that round to the same displayed value after unit conversion).
 */
export function formatTemperatureRange(
    temperaturesCelsius: readonly (number | null | undefined)[],
    preferredUnit: TemperatureUnit = 'celsius'
): FormattedTemperatureRange | null {
    const finite = temperaturesCelsius.filter(
        (value): value is number => typeof value === 'number' && Number.isFinite(value)
    );
    if (finite.length === 0) {
        return null;
    }

    const low = formatTemperature(Math.min(...finite), preferredUnit);
    const high = formatTemperature(Math.max(...finite), preferredUnit);
    if (!low || !high || low === high) {
        return null;
    }

    return { low, high };
}
