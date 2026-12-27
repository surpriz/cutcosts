import { findingsAPI } from "@/lib/api";
import { daysSince } from "@/lib/dates";
import type { ActionPage, PriorityAction } from "@/types/actions";

const DAYS_PER_MONTH = 30.4;

const PAGE_SIZE = 100;
const MAX_PAGES = 10;

/**
 * Every action, not only the first page: risks rank first, so on an account
 * with many flaws the savings come last.
 */
export async function fetchAllActions(accountId?: string): Promise<ActionPage> {
  const first = await findingsAPI.listPriorityActions(PAGE_SIZE, 0, accountId);
  const items = [...first.items];
  for (let page = 1; page < MAX_PAGES && !first.redacted && items.length < first.total; page++) {
    const next = await findingsAPI.listPriorityActions(PAGE_SIZE, page * PAGE_SIZE, accountId);
    if (next.items.length === 0) break;
    items.push(...next.items);
  }
  return { ...first, items };
}

export interface VerifiedSaving {
  action: PriorityAction;
  monthly: number;
  /** Paid for nothing since CutCosts first saw it: never before, which nobody measured. */
  lost: number;
  days: number;
}

/** The actions that save money, biggest first. A pure risk is not one of them. */
export function verifiedSavings(page: ActionPage, now: Date = new Date()): VerifiedSaving[] {
  return page.items
    .map((action) => {
      const monthly = Number(action.monthly_saving);
      const days = daysSince(action.finding.first_seen_at, now);
      return { action, monthly, days, lost: (monthly / DAYS_PER_MONTH) * days };
    })
    .filter((saving) => saving.monthly > 0)
    .sort((a, b) => b.monthly - a.monthly);
}

/** Saving per region, biggest first. Free plans do not receive the region. */
export function byRegion(savings: VerifiedSaving[]): { name: string; value: number }[] {
  const totals = new Map<string, number>();
  for (const { action, monthly } of savings) {
    if (action.finding.redacted) continue;
    const region = action.finding.region ?? "global";
    totals.set(region, (totals.get(region) ?? 0) + monthly);
  }
  return Array.from(totals, ([name, value]) => ({ name, value })).sort((a, b) => b.value - a.value);
}

/** The leads of the older scanner, minus what the verified list already shows. */
export function withoutVerified<T extends { resource_id?: string | null }>(
  resources: T[],
  page: ActionPage | null
): T[] {
  const known = new Set(
    (page?.items ?? []).flatMap(({ finding }) =>
      finding.redacted ? [] : [finding.resource_identifier]
    )
  );
  return resources.filter(({ resource_id: id }) => !id || !known.has(id));
}
