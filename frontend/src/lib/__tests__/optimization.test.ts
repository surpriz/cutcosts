import { actionLabel, effectivePriority, hasSavings } from "../optimization";
import { calculateCostByType } from "../chartHelpers";
import type { AllCloudResource, OrphanResourceStats } from "@/types";

const resource = (savings: number, priority = "high", optimizable = true) =>
  ({
    is_optimizable: optimizable,
    optimization_priority: priority,
    potential_monthly_savings: savings,
  }) as AllCloudResource;

describe("optimization labels", () => {
  it("never calls a case that saves nothing urgent", () => {
    expect(hasSavings(resource(0.004))).toBe(false);
    expect(effectivePriority(resource(0.004))).toBe("low");
    expect(effectivePriority(resource(12))).toBe("high");
    expect(effectivePriority(resource(0, "none", false))).toBe("none");
  });

  it("turns a scanner code into words and leaves sentences alone", () => {
    expect(actionLabel("reduce_retention")).toBe("Reduce retention");
    expect(actionLabel("Delete empty S3 bucket")).toBe("Delete empty S3 bucket");
  });
});

it("charts savings by type from the totals, which are never masked", () => {
  const stats = { by_type: { a: 3, b: 1 }, cost_by_type: { a: 5, b: 90 } };
  expect(calculateCostByType(stats as unknown as OrphanResourceStats)).toEqual([
    { type: "B", cost: 90, count: 1 },
    { type: "A", cost: 5, count: 3 },
  ]);
  expect(calculateCostByType(null)).toEqual([]);
});
