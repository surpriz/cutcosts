import "@testing-library/jest-dom";
import { cloneElement, type ReactElement } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import { findingsAPI } from "@/lib/api";
import { weekSlots } from "@/lib/scoreHistory";
import type { ScoreChange, ScorePoint } from "@/types/scoreHistory";
import { ScoreHistory } from "../ScoreHistory";

jest.mock("@/lib/api", () => ({ findingsAPI: { scoreHistory: jest.fn() } }));
// jsdom has no layout: give the chart a size, so its real marks are drawn.
jest.mock("recharts", () => ({
  ...jest.requireActual("recharts"),
  ResponsiveContainer: ({ children }: { children: ReactElement }) =>
    cloneElement(children, { width: 600, height: 200 }),
}));

const load = findingsAPI.scoreHistory as jest.Mock;

const point = (week: string, score: number, extra: Partial<ScorePoint> = {}): ScorePoint => ({
  week,
  date: week,
  score,
  risk_penalty: "10.00",
  waste_penalty: "0.00",
  partial: false,
  checks_incomplete: false,
  ...extra,
});

const change = (extra: Partial<ScoreChange> = {}): ScoreChange => ({
  comparison: "compared",
  previous_date: "2027-01-11",
  delta: 10,
  reason: "findings_resolved",
  findings_resolved: 3,
  new_findings: 0,
  savings_realized: "20.00",
  currency: "EUR",
  ...extra,
});

const show = (locale: "en" | "fr" = "en") =>
  render(
    <NextIntlClientProvider locale={locale} messages={locale === "fr" ? fr : en}>
      <ScoreHistory refreshKey="k" />
    </NextIntlClientProvider>,
  );

const POINTS = [
  point("2026-12-28", 60, { partial: true }),
  point("2027-01-04", 55),
  // no scan on the week of 2027-01-11
  point("2027-01-18", 70),
  point("2027-01-25", 80),
];

describe("weekSlots", () => {
  it("leaves a week without a scan empty, across two years", () => {
    expect(weekSlots(POINTS).map(({ week, full, partial }) => [week, full, partial])).toEqual([
      ["2026-12-28", null, 60],
      ["2027-01-04", 55, null],
      ["2027-01-11", null, null],
      ["2027-01-18", 70, null],
      ["2027-01-25", 80, null],
    ]);
    expect(weekSlots([])).toEqual([]);
  });
});

describe("Score history", () => {
  it("draws one dot per scan week, a cut line, straight segments and a hollow partial dot", async () => {
    load.mockResolvedValue({ redacted: false, points: POINTS, change: change() });
    const { container } = show();

    expect(await screen.findByText("Up 10 points from the week before")).toBeInTheDocument();
    expect(screen.getAllByTestId("score-dot")).toHaveLength(3);
    expect(screen.getAllByTestId("partial-dot")).toHaveLength(1);
    expect(screen.getByTestId("partial-dot")).toHaveAttribute("fill", "#FFFFFF");
    const [full, partial] = [...container.querySelectorAll(".recharts-line")].map(
      (line) => line.querySelector(".recharts-line-curve")?.getAttribute("d") ?? "",
    );
    // Cut at the empty week, and the partial score is joined to nothing.
    expect(full?.match(/M/g)).toHaveLength(2);
    expect(full?.match(/L/g)).toHaveLength(1);
    expect(partial).not.toMatch(/L/);
    expect(`${full}${partial}`).not.toMatch(/C/); // straight, never smoothed
    expect(screen.getByText(en.scoreHistory.gap)).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "No scan", hidden: true })).toBeInTheDocument();
  });

  it.each([
    [change(), "Raison principale : 3 constats résolus."],
    [
      change({ delta: -1, reason: "new_findings", new_findings: 1 }),
      "Raison principale : 1 nouveau constat.",
    ],
    [change({ reason: "savings_realized" }), /20,00\s€ par mois d'économies constatées/],
    [change({ reason: "savings_realized", savings_realized: null }), /montant inconnu/],
    [change({ reason: "other" }), fr.scoreHistory.reason.other],
    [change({ delta: 0, reason: null }), fr.scoreHistory.delta.same],
    [
      change({ comparison: "not_comparable", delta: null, reason: null }),
      fr.scoreHistory.comparison.not_comparable,
    ],
    [
      change({ comparison: "no_previous_week", delta: null, reason: null }),
      fr.scoreHistory.comparison.no_previous_week,
    ],
  ])("explains the change in French (%#)", async (value, expected) => {
    load.mockResolvedValue({ redacted: false, points: POINTS.slice(2), change: value });
    show("fr");
    expect(await screen.findByText(expected)).toBeInTheDocument();
  });

  it("invites a free account to a paid plan and draws nothing", async () => {
    load.mockResolvedValue({ redacted: true, points: [point("2027-01-25", 80)], change: null });
    const { container } = show();

    expect(await screen.findByText(/^Paid plans show/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/pricing");
    expect(container.querySelector("svg")).toBeNull();
  });

  it("says when it could not load, and retries", async () => {
    load.mockRejectedValueOnce(new Error("down"));
    load.mockResolvedValueOnce({ redacted: false, points: POINTS, change: change() });
    show();

    fireEvent.click(await screen.findByRole("button", { name: en.findings.retry }));
    expect(await screen.findByText("Up 10 points from the week before")).toBeInTheDocument();
  });
});
