import { describe, expect, it } from 'vitest';
import { formatTemperature, formatTemperatureRange } from './temperature';

describe('formatTemperature', () => {
    it('formats Celsius and Fahrenheit values and avoids negative zero', () => {
        expect(formatTemperature(-1.6, 'celsius')).toBe('-1.6°C');
        expect(formatTemperature(0, 'fahrenheit')).toBe('32.0°F');
        expect(formatTemperature(-0.02, 'celsius')).toBe('0.0°C');
        expect(formatTemperature(-0.05, 'celsius')).toBe('-0.1°C');
        expect(formatTemperature(0.05, 'celsius')).toBe('0.1°C');
        expect(formatTemperature(-17.78, 'fahrenheit')).toBe('0.0°F');
        expect(formatTemperature(null, 'celsius')).toBe('');
        expect(formatTemperature(Number.NaN, 'celsius')).toBe('');
    });
});

describe('formatTemperatureRange', () => {
    it('returns null when there are no finite readings or only a single value', () => {
        expect(formatTemperatureRange([], 'celsius')).toBeNull();
        expect(formatTemperatureRange([null, undefined, Number.NaN], 'celsius')).toBeNull();
        expect(formatTemperatureRange([-1.6], 'celsius')).toBeNull();
        expect(formatTemperatureRange([-1.6, -1.6], 'celsius')).toBeNull();
    });

    it('returns null when distinct raw readings round to the same displayed temperature', () => {
        expect(formatTemperatureRange([-1.62, -1.58], 'celsius')).toBeNull();
        expect(formatTemperatureRange([-0.02, 0.02], 'celsius')).toBeNull();
        // 10.04°C -> 10.0°C / 50.072°F (50.1°F); 10.06°C -> 10.1°C / 50.108°F (50.1°F).
        // Distinct in Celsius, identical after Fahrenheit conversion and rounding.
        expect(formatTemperatureRange([10.04, 10.06], 'celsius')).toEqual({
            low: '10.0°C',
            high: '10.1°C'
        });
        expect(formatTemperatureRange([10.04, 10.06], 'fahrenheit')).toBeNull();
    });

    it('returns formatted low and high values when displayed temperatures differ', () => {
        expect(formatTemperatureRange([3.2, -1.6, 0.4], 'celsius')).toEqual({
            low: '-1.6°C',
            high: '3.2°C'
        });
        expect(formatTemperatureRange([0, 10], 'fahrenheit')).toEqual({
            low: '32.0°F',
            high: '50.0°F'
        });
    });
});
