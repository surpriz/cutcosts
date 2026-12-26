import "@testing-library/jest-dom";
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import { findingsAPI } from "@/lib/api";
import { SavingsSummary } from "../SavingsSummary";

jest.mock("@/lib/api", () => ({ findingsAPI: { listPriorityActions: jest.fn() } }));
const load = findingsAPI.listPriorityActions as jest.Mock;

const show = () =>
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      <SavingsSummary />
    </NextIntlClientProvider>
  );

it("shows the figure of the priority actions", async () => {
  load.mockResolvedValue({
    items: [],
    health_score: null,
    currency: "EUR",
    total_monthly_saving: "21.00",
    total_monthly_waste: "21.00",
    saving_by_resource_type: [
      { resource_type: "load_balancer", findings: 1, monthly_saving: "20.57" },
    ],
    flaws_by_severity: { critical: 0, high: 0, medium: 0, low: 0 },
    fx_date: null,
  });
  show();
  expect(await screen.findByText("€21/month")).toBeInTheDocument();
  expect(screen.getByText("€20.57/month")).toBeInTheDocument();
});

it("shows no figure when it cannot be loaded", async () => {
  load.mockRejectedValue(new Error("down"));
  const { container } = show();
  expect(await screen.findByText(en.savingsNotice.unavailable)).toBeInTheDocument();
  expect(container).not.toHaveTextContent("€");
});
