import "@testing-library/jest-dom";
import { render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import fr from "../../../../messages/fr.json";
import { fetchAllActions, verifiedSavings, withoutVerified } from "@/lib/verifiedSavings";
import { findingsAPI } from "@/lib/api";
import type { ActionPage } from "@/types/actions";
import { VerifiedSavings } from "../VerifiedSavings";

jest.mock("@/lib/api", () => ({ findingsAPI: { listPriorityActions: jest.fn() } }));
beforeAll(() => {
  global.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

const daysAgo = (days: number) =>
  new Date(Date.now() - days * 86_400_000).toISOString().replace("Z", "");

const action = (id: string, saving: string, extra: object = {}) => ({
  finding: {
    id,
    redacted: false,
    resource_type: "ecs_service",
    resource_identifier: `arn:${id}`,
    resource_name: id,
    region: "eu-west-3",
    title_fr: "Service trop grand",
    title_en: "Oversized service",
    first_seen_at: daysAgo(30),
    fix_guidance: { why_fr: "Pic à 26 %.", summary_fr: "Réduire.", why_en: "", summary_en: "", cli: "x" },
    ...extra,
  },
  closes: [],
  monthly_saving: saving,
  currency: "EUR",
});

const page = (items: object[], extra: object = {}) =>
  ({
    items,
    total: items.length,
    redacted: false,
    currency: "EUR",
    total_monthly_saving: "130.40",
    saving_by_resource_type: [
      { resource_type: "ecs_service", findings: 2, monthly_saving: "130.40" },
      { resource_type: "account", findings: 1, monthly_saving: "0" },
    ],
    ...extra,
  }) as unknown as ActionPage;

const show = (data: ActionPage) =>
  render(
    <NextIntlClientProvider locale="fr" messages={fr}>
      <VerifiedSavings page={data} />
    </NextIntlClientProvider>
  );

it("shows how much, why and since when, biggest first, without pure risks", () => {
  show(page([action("small", "30.40"), action("risk", "0"), action("big", "100")]));

  const rows = screen.getAllByRole("listitem").filter((row) => /mois/.test(row.textContent ?? ""));
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent("big");
  expect(within(rows[1]!).getByText("Pic à 26 %.")).toBeInTheDocument();
  // 30.40 a month is 1 a day: thirty days seen, thirty euros lost.
  expect(rows[1]).toHaveTextContent(/30,00\s€ déjà perdus/);
  expect(screen.queryByText("risk")).not.toBeInTheDocument();
});

it("claims no loss before the first scan that saw it", () => {
  const [saving] = verifiedSavings(page([action("new", "100", { first_seen_at: daysAgo(0) })]));
  expect(saving).toMatchObject({ days: 0, lost: 0 });
});

it("keeps names, regions and losses for paid plans", () => {
  const hidden = { redacted: true, resource_name: undefined, region: undefined, fix_guidance: undefined };
  show(page([action("secret", "100", hidden)], { redacted: true }));
  expect(screen.queryByText(fr.verifiedSavings.byRegion)).not.toBeInTheDocument();
  expect(screen.queryByText(fr.verifiedSavings.lost)).not.toBeInTheDocument();
  expect(screen.getByText("Service trop grand")).toBeInTheDocument();
});

it("says so when there is nothing to save", () => {
  show(page([], { saving_by_resource_type: [], total_monthly_saving: "0" }));
  expect(screen.getByText(fr.verifiedSavings.none)).toBeInTheDocument();
});

it("does not list a verified resource again among the leads", () => {
  const leads = [{ resource_id: "arn:big" }, { resource_id: "other" }];
  expect(withoutVerified(leads, page([action("big", "100")]))).toEqual([{ resource_id: "other" }]);
  expect(withoutVerified(leads, null)).toHaveLength(2);
});

it("reads every page: savings rank after the risks", async () => {
  const list = findingsAPI.listPriorityActions as jest.Mock;
  list
    .mockResolvedValueOnce(page([action("risk", "0")], { total: 2 }))
    .mockResolvedValueOnce(page([action("big", "100")], { total: 2 }));
  expect((await fetchAllActions("acc")).items).toHaveLength(2);
  expect(list).toHaveBeenLastCalledWith(100, 100, "acc");
});
