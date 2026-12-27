import { apiDate, daysSince } from "../dates";

it("reads a timestamp without a zone as UTC", () => {
  expect(apiDate("2026-12-27T18:52:05").toISOString()).toBe("2026-12-27T18:52:05.000Z");
  expect(apiDate("2026-12-27T18:52:05Z").toISOString()).toBe("2026-12-27T18:52:05.000Z");
  expect(apiDate("2026-12-27T19:52:05+01:00").toISOString()).toBe("2026-12-27T18:52:05.000Z");
});

it("counts whole days and never goes below zero", () => {
  const now = new Date("2026-12-27T12:00:00Z");
  expect(daysSince("2026-12-20T11:00:00", now)).toBe(7);
  expect(daysSince("2026-12-28T00:00:00", now)).toBe(0);
});
