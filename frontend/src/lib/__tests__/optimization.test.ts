import { actionLabel, effectivePriority, hasSavings } from "../optimization";
import type { AllCloudResource } from "@/types";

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
