import { adviceFor, isMinor, looksUnused } from "../advice";
import type { OrphanResource } from "@/types";

const resource = (resource_type: string, resource_metadata: object | null) =>
  ({ resource_type, resource_metadata }) as OrphanResource;

describe("advice", () => {
  it.each([
    ["eks_cluster", { orphan_type: "spot_not_used", orphan_reason: "100% On-Demand nodes" }],
    ["s3_bucket", { orphan_type: "excessive_versions", orphan_reason: "3 objects" }],
    ["rds_instance", { orphan_type: "multi_az_waste", orphan_reason: "Multi-AZ" }],
    ["ebs_snapshot_redundant", { orphan_type: "redundant_snapshot" }],
    ["something_new", null],
  ])("never suggests deleting a %s that may be in use", (type, metadata) => {
    const advice = adviceFor(resource(type, metadata));
    expect(advice).toContain("do not delete it");
    expect(advice).not.toMatch(/then delete/);
  });

  it("repeats the real finding", () => {
    expect(adviceFor(resource("eks_cluster", { orphan_reason: "All nodes below 20% CPU" }))).toBe(
      "All nodes below 20% CPU. Nothing shows that this resource is unused: do not delete it."
    );
  });

  it("allows deletion, after a check and a backup, only for what serves nothing", () => {
    for (const unused of [
      resource("load_balancer", { orphan_type: "no_target_groups" }),
      resource("ebs_volume_unattached", {}),
    ]) {
      expect(looksUnused(unused)).toBe(true);
      expect(adviceFor(unused)).toMatch(/Check with its owner.*back up.*then delete it/);
    }
  });

  it("does not contradict itself about a function nobody called", () => {
    const advice = adviceFor(resource("lambda_function", { orphan_type: "zero_invocations" }));
    expect(advice).toMatch(/Ask its owner/);
    expect(advice).not.toMatch(/Nothing shows|delete/);
  });

  it("never takes a hidden amount for a small one", () => {
    const saving = (estimated_monthly_cost: number | null) => isMinor({ estimated_monthly_cost });
    expect([0, 0.99, 1, 154, null].map(saving)).toEqual([true, true, false, false, false]);
  });
});
