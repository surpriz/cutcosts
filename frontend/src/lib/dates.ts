const HAS_ZONE = /(Z|[+-]\d{2}:?\d{2})$/;

/**
 * A timestamp of the API. They are in UTC but do not say so, and a browser
 * would read them as local time: an hour or two off in Europe.
 */
export function apiDate(value: string): Date {
  return new Date(HAS_ZONE.test(value) ? value : `${value}Z`);
}

/** Whole days since a timestamp, never negative. */
export function daysSince(value: string, now: Date = new Date()): number {
  return Math.max(0, Math.floor((now.getTime() - apiDate(value).getTime()) / 86_400_000));
}
