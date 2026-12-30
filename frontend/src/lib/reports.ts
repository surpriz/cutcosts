/** "2026-12" as "December 2026", without shifting it to the reader's time zone. */
export function formatPeriod(period: string, locale: string): string {
  return new Date(`${period}-01T00:00:00Z`).toLocaleDateString(locale, {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** The month after a period: "2026-12" gives "2027-01". */
export function nextPeriod(period: string): string {
  const [year = 0, month = 1] = period.split("-").map(Number);
  return new Date(Date.UTC(year, month, 1)).toISOString().slice(0, 7);
}

/** File name chosen by the API, when the browser lets us read it. */
export function attachmentName(header: string | null, fallback: string): string {
  return header?.match(/filename="([^"/\\]+)"/)?.[1] ?? fallback;
}
