import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import { findingsAPI } from "@/lib/api";
import { PriorityActions } from "../PriorityActions";

jest.mock("@/lib/api", () => ({
  findingsAPI: { listFindings: jest.fn(), listPriorityActions: jest.fn() },
  demoAPI: { listFindings: jest.fn(), listPriorityActions: jest.fn() },
  scansAPI: { list: jest.fn().mockResolvedValue([]) },
}));
let accounts: { id: string; account_name: string }[] = [];
const fetchAccounts = jest.fn();
jest.mock("@/stores/useAccountStore", () => ({
  useAccountStore: () => ({ accounts, fetchAccounts }),
}));

const load = findingsAPI.listPriorityActions as jest.Mock;
const page = (redacted: boolean) => ({
  items: [],
  total: 0,
  limit: 25,
  offset: 0,
  redacted,
  hidden: 0,
  health_score: null,
  currency: "EUR",
  total_monthly_saving: "0",
  total_monthly_waste: "0",
  saving_by_resource_type: [],
  flaws_by_severity: { critical: 0, high: 0, medium: 0, low: 0 },
  fx_date: null,
});
const show = async (redacted = false) => {
  load.mockReset().mockResolvedValue(page(redacted));
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      <PriorityActions />
    </NextIntlClientProvider>
  );
  await screen.findByText(en.priorityActions.savings.label);
};
const filter = () => screen.queryByLabelText(en.priorityActions.account.label);

it("asks the server for the chosen account only", async () => {
  accounts = [
    { id: "a1", account_name: "One" },
    { id: "a2", account_name: "Two" },
  ];
  await show();
  expect(load).toHaveBeenLastCalledWith(25, 0, undefined);

  fireEvent.change(filter()!, { target: { value: "a2" } });

  await waitFor(() => expect(load).toHaveBeenLastCalledWith(25, 0, "a2"));
  expect(screen.getByText(en.priorityActions.account.scoreNote)).toBeInTheDocument();
});

it("offers no filter with a single account", async () => {
  accounts = [{ id: "a1", account_name: "One" }];
  await show();
  expect(filter()).not.toBeInTheDocument();
});

it("offers no filter on the free preview", async () => {
  accounts = [
    { id: "a1", account_name: "One" },
    { id: "a2", account_name: "Two" },
  ];
  await show(true);
  expect(filter()).not.toBeInTheDocument();
});
