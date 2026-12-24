export interface ReadableFixGuidance {
  summary: string;
  why: string;
  cli: string;
  reversible: boolean;
  prerequisites: string[];
}

/** Fix guidance in the reader's language, or null when withheld or incomplete. */
export function readFixGuidance(
  raw: Record<string, unknown> | null,
  locale: string,
): ReadableFixGuidance | null {
  if (!raw) return null;
  const language = locale === "fr" ? "fr" : "en";
  const summary = raw[`summary_${language}`];
  const why = raw[`why_${language}`];
  const { cli, reversible, prerequisites } = raw;
  if (typeof summary !== "string" || typeof why !== "string" || typeof cli !== "string") {
    return null;
  }
  return {
    summary,
    why,
    cli,
    // Unknown counts as irreversible: warn rather than reassure.
    reversible: reversible === true,
    prerequisites: Array.isArray(prerequisites)
      ? prerequisites.filter((step): step is string => typeof step === "string")
      : [],
  };
}

/** A calendar day ("2027-01-11"), without shifting it to the reader's time zone. */
export function formatDay(day: string, locale: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString(locale, { timeZone: "UTC" });
}
