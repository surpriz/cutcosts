/** "2026-12" as "December 2026", without shifting it to the reader's time zone. */
export function formatPeriod(period: string, locale: string): string {
  return new Date(`${period}-01T00:00:00Z`).toLocaleDateString(locale, {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** File name chosen by the API, when the browser lets us read it. */
export function attachmentName(header: string | null, fallback: string): string {
  return header?.match(/filename="([^"/\\]+)"/)?.[1] ?? fallback;
}
