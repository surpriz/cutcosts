/**
 * Server-side read of the public plans, for pages rendered on the server.
 * Prices come from the database through the API: nothing is hard-coded here.
 */
import type { SubscriptionPlan } from "@/types/subscription";

/** Plans change rarely: re-read them at most every 5 minutes. */
const REVALIDATE_SECONDS = 300;

/**
 * Inside Docker the server can reach the backend directly (API_INTERNAL_URL,
 * e.g. http://backend:8000). Otherwise it goes through the public URL.
 */
function apiBaseUrl(): string {
  return (
    process.env.API_INTERNAL_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://localhost:8000"
  ).replace(/\/+$/, "");
}

/** Active plans, or null if the API cannot be reached. Never made-up prices. */
export async function getPublicPlans(): Promise<SubscriptionPlan[] | null> {
  try {
    const response = await fetch(`${apiBaseUrl()}/api/v1/subscriptions/plans`, {
      next: { revalidate: REVALIDATE_SECONDS },
      headers: { Accept: "application/json" },
    });
    if (!response.ok) {
      console.error(`Pricing: plans API answered ${response.status}`);
      return null;
    }
    const plans = (await response.json()) as SubscriptionPlan[];
    return Array.isArray(plans) ? plans.filter((plan) => plan.is_active !== false) : null;
  } catch (error) {
    console.error("Pricing: plans API unreachable", error instanceof Error ? error.message : error);
    return null;
  }
}
