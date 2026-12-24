/**
 * Plan helpers shared by the public pricing page (server) and the upgrade
 * dialog (client). Prices always come from the API, never from this file.
 */
import type { SubscriptionPlan } from "@/types/subscription";
import { formatMoney } from "./money";

/** The plan we highlight on the pricing page. */
export const POPULAR_PLAN = "starter";

/**
 * Plans whose description has a translation in messages/. Pro and Enterprise
 * are no longer sold but some accounts may still be on them.
 */
export const KNOWN_PLANS = ["free", "starter", "pro", "enterprise"] as const;
export type KnownPlan = (typeof KNOWN_PLANS)[number];

export function isKnownPlan(name: string): name is KnownPlan {
  return (KNOWN_PLANS as readonly string[]).includes(name);
}

export function sortPlans<T extends Pick<SubscriptionPlan, "price_monthly">>(plans: T[]): T[] {
  return [...plans].sort((a, b) => Number(a.price_monthly) - Number(b.price_monthly));
}

/**
 * "€29" for a round price, "€29.50" otherwise, in the plan's own currency.
 * The API sends decimals as strings: both work.
 */
export function formatPlanPrice(
  plan: Pick<SubscriptionPlan, "price_monthly" | "currency">,
  locale: string
): string {
  const value = Number(plan.price_monthly);
  return formatMoney(plan.price_monthly, plan.currency, locale, {
    compact: Number.isInteger(value),
  });
}

/** A feature line: a key under `pricing.features` plus its ICU values. */
export interface PlanFeature {
  key: string;
  values?: Record<string, number>;
}

/** Feature lines of a plan, derived from its limits and flags in the database. */
export function planFeatures(plan: SubscriptionPlan): PlanFeature[] {
  const features: PlanFeature[] = [];

  features.push(
    plan.max_scans_per_month === null
      ? { key: "unlimitedScans" }
      : { key: "scansPerMonth", values: { count: plan.max_scans_per_month } }
  );
  features.push(
    plan.max_cloud_accounts === null
      ? { key: "unlimitedAccounts" }
      : { key: "cloudAccounts", values: { count: plan.max_cloud_accounts } }
  );

  if (Number(plan.price_monthly) === 0) {
    features.push({ key: "wasteSummary" }, { key: "countByType" }, { key: "savingsPotential" });
  } else {
    features.push({ key: "fullDetails" }, { key: "takeAction" }, { key: "costIntelligence" });
  }

  if (plan.has_ai_chat) features.push({ key: "aiChat" });
  if (plan.has_impact_tracking) features.push({ key: "impactTracking" });
  if (plan.has_email_notifications) features.push({ key: "emailNotifications" });
  if (plan.has_api_access) features.push({ key: "apiAccess" });
  if (plan.has_priority_support) features.push({ key: "prioritySupport" });

  return features;
}

/** Cheapest plan with a price: the one to suggest to a free account. */
export function cheapestPaidPlan<T extends Pick<SubscriptionPlan, "price_monthly">>(
  plans: T[]
): T | undefined {
  return sortPlans(plans).find((plan) => Number(plan.price_monthly) > 0);
}
