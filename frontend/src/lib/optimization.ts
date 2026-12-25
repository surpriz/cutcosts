import type { AllCloudResource, OptimizationPriority } from "@/types";

type Optimizable = Pick<
  AllCloudResource,
  "is_optimizable" | "optimization_priority" | "potential_monthly_savings"
>;

/** Below half a cent, the amount shows as $0.00: there is nothing to save. */
export function hasSavings(resource: Optimizable): boolean {
  return resource.potential_monthly_savings >= 0.005;
}

/** Scanners rate a case by its kind. One that saves nothing is never urgent. */
export function effectivePriority(resource: Optimizable): OptimizationPriority {
  if (resource.is_optimizable && !hasSavings(resource)) return "low" as OptimizationPriority;
  return resource.optimization_priority;
}

/** Some scanners store a code ("reduce_retention") instead of a sentence. */
export function actionLabel(action: string): string {
  if (!/^[a-z]+(_[a-z]+)+$/.test(action)) return action;
  const words = action.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}
