import type { ScorePoint } from "@/types/scoreHistory";

const WEEK_MS = 7 * 86_400_000;

export interface WeekSlot {
  /** Monday, "2027-01-11". */
  week: string;
  /**
   * Two lines, never joined: a partial score leaves the waste out, so it cannot
   * be compared with a full one. Both are null for a week without a scan.
   */
  full: number | null;
  partial: number | null;
  point: ScorePoint | null;
}

/** Every week from the first point to the last. Missing weeks stay empty. */
export function weekSlots(points: ScorePoint[]): WeekSlot[] {
  const [oldest] = points;
  const newest = points[points.length - 1];
  if (!oldest || !newest) return [];
  const byWeek = new Map(points.map((point) => [point.week, point]));
  const first = Date.parse(`${oldest.week}T00:00:00Z`);
  const last = Date.parse(`${newest.week}T00:00:00Z`);
  const slots: WeekSlot[] = [];
  for (let time = first; time <= last; time += WEEK_MS) {
    const week = new Date(time).toISOString().slice(0, 10);
    const point = byWeek.get(week) ?? null;
    slots.push({
      week,
      full: point && !point.partial ? point.score : null,
      partial: point?.partial ? point.score : null,
      point,
    });
  }
  return slots;
}
