import en from "../../../messages/en.json";
import fr from "../../../messages/fr.json";
import {
  KNOWN_PLANS,
  POPULAR_PLAN,
  cheapestPaidPlan,
  formatPlanPrice,
  planFeatures,
  sortPlans,
} from "../plans";
import type { SubscriptionPlan } from "@/types/subscription";

const plain = (value: string) => value.replace(/[\u00a0\u202f]/g, " ");

function plan(overrides: Partial<SubscriptionPlan>): SubscriptionPlan {
  return {
    id: "id",
    name: "pro",
    display_name: "Pro",
    description: null,
    price_monthly: "29.00",
    currency: "EUR",
    stripe_price_id: null,
    max_scans_per_month: null,
    max_cloud_accounts: 5,
    has_finding_details: true,
    has_ai_chat: false,
    has_impact_tracking: false,
    has_email_notifications: false,
    has_api_access: false,
    has_priority_support: false,
    is_active: true,
    ...overrides,
  };
}

describe("formatPlanPrice", () => {
  it("shows the price from the API in its own currency, without cents when round", () => {
    expect(formatPlanPrice(plan({ price_monthly: "29.00" }), "en")).toBe("€29");
    expect(plain(formatPlanPrice(plan({ price_monthly: "99.00" }), "fr"))).toBe("99 €");
    expect(formatPlanPrice(plan({ price_monthly: "0.00" }), "en")).toBe("€0");
  });

  it("keeps the cents when there are some", () => {
    expect(formatPlanPrice(plan({ price_monthly: "149.50" }), "en")).toBe("€149.50");
  });

  it("never invents a price", () => {
    expect(formatPlanPrice(plan({ price_monthly: "" }), "en")).toBe("—");
  });
});

describe("sortPlans", () => {
  it("orders by price, numbers or decimal strings, without mutating the input", () => {
    const input = [
      plan({ name: "enterprise", price_monthly: "99.00" }),
      plan({ name: "free", price_monthly: "0.00" }),
      plan({ name: "pro", price_monthly: 29 }),
    ];
    expect(sortPlans(input).map((p) => p.name)).toEqual(["free", "pro", "enterprise"]);
    expect(input[0]?.name).toBe("enterprise");
  });
});

describe("planFeatures", () => {
  it("derives limits from the database values", () => {
    const keys = planFeatures(plan({ max_cloud_accounts: null })).map((f) => f.key);
    expect(keys).toContain("unlimitedScans");
    expect(keys).toContain("unlimitedAccounts");

    const limited = planFeatures(plan({ max_scans_per_month: 5, max_cloud_accounts: 1 }));
    expect(limited).toContainEqual({ key: "scansPerMonth", values: { count: 5 } });
    expect(limited).toContainEqual({ key: "cloudAccounts", values: { count: 1 } });
  });

  it("only lists what the plan really has", () => {
    const free = planFeatures(plan({ price_monthly: "0.00" })).map((f) => f.key);
    expect(free).toContain("wasteSummary");
    expect(free).not.toContain("fullDetails");
    expect(free).not.toContain("apiAccess");

    const full = planFeatures(plan({ has_api_access: true, has_priority_support: true })).map(
      (f) => f.key
    );
    expect(full).toEqual(expect.arrayContaining(["fullDetails", "apiAccess", "prioritySupport"]));
  });

  it("has a translation for every feature line", () => {
    const all = planFeatures(
      plan({
        max_scans_per_month: 5,
        has_ai_chat: true,
        has_impact_tracking: true,
        has_email_notifications: true,
        has_api_access: true,
        has_priority_support: true,
      })
    ).concat(planFeatures(plan({ price_monthly: 0, max_cloud_accounts: null })));
    for (const messages of [en, fr]) {
      for (const feature of all) {
        expect(messages.pricing.features).toHaveProperty(feature.key);
      }
    }
  });
});

describe("pricing page content", () => {
  it("highlights the Starter plan", () => {
    expect(POPULAR_PLAN).toBe("starter");
  });

  it("translates every known plan", () => {
    for (const messages of [en, fr]) {
      for (const name of KNOWN_PLANS) {
        expect(messages.pricing.plans[name].description).toBeTruthy();
      }
    }
  });

  it("writes no price by hand in the translations", () => {
    expect(JSON.stringify([en, fr])).not.toMatch(/[€$]\s?\d|\d\s?[€$]/);
  });
});

describe("cheapestPaidPlan", () => {
  it("suggests the cheapest plan that has a price", () => {
    const plans = [
      plan({ name: "growth", price_monthly: "449.00" }),
      plan({ name: "free", price_monthly: "0.00" }),
      plan({ name: "starter", price_monthly: "149.00" }),
    ];
    expect(cheapestPaidPlan(plans)?.name).toBe("starter");
  });

  it("suggests nothing when only the free plan is on sale", () => {
    expect(cheapestPaidPlan([plan({ name: "free", price_monthly: "0.00" })])).toBeUndefined();
  });
});
