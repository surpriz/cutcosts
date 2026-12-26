import { availableStatusActions, findingsQuery, resourceLabel, snoozeUntil, STATUS_VIEWS } from "../findings";

describe("status actions", () => {
  it("never offers to resolve by hand", () => {
    for (const status of ["open", "acknowledged", "snoozed", "ignored", "resolved"] as const) {
      expect(availableStatusActions(status)).not.toContain("resolved");
    }
  });

  it("leaves a resolved finding alone", () => {
    expect(availableStatusActions("resolved")).toEqual([]);
  });

  it("lets a snoozed or ignored finding be reopened", () => {
    expect(availableStatusActions("snoozed")).toEqual(["open"]);
    expect(availableStatusActions("ignored")).toEqual(["open"]);
  });

  it("does not offer the current status", () => {
    expect(availableStatusActions("open")).not.toContain("open");
    expect(availableStatusActions("acknowledged")).not.toContain("acknowledged");
  });
});

describe("snoozeUntil", () => {
  it("adds whole days in UTC", () => {
    const now = new Date("2027-01-10T08:00:00Z");
    expect(snoozeUntil(7, now)).toBe("2027-01-17T08:00:00.000Z");
  });

  it("refuses a snooze that ends now or in the past", () => {
    expect(() => snoozeUntil(0)).toThrow(RangeError);
    expect(() => snoozeUntil(-3)).toThrow(RangeError);
  });
});

describe("findingsQuery", () => {
  it("repeats status and skips empty filters", () => {
    expect(findingsQuery({ status: [...STATUS_VIEWS.active], limit: 25, offset: 0 })).toBe(
      "?status=open&status=acknowledged&status=snoozed&limit=25&offset=0"
    );
    expect(findingsQuery()).toBe("");
  });
});

describe("resourceLabel", () => {
  const label = (resource_name: string | null, resource_identifier: string | null, region: string | null) =>
    resourceLabel({ resource_name, resource_identifier, region });

  it("does not repeat a name already in the identifier, or the reverse", () => {
    expect(label("logs", "arn:aws:s3:::logs", "eu-north-1")).toBe("arn:aws:s3:::logs · eu-north-1");
    expect(label("scanner/AKIAEXAMPLE", "AKIAEXAMPLE", null)).toBe("scanner/AKIAEXAMPLE");
  });

  it("keeps both when they differ, and skips what is missing", () => {
    expect(label("web", "i-0abc", "eu-west-3")).toBe("web · i-0abc · eu-west-3");
    expect(label(null, "vol-0abc", null)).toBe("vol-0abc");
  });
});
