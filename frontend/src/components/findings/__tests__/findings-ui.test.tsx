import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import FindingsPage from "@/app/dashboard/findings/page";
import { FindingCard } from "../FindingCard";
import { findingsAPI } from "@/lib/api";
import type { Finding } from "@/types/findings";

jest.mock("@/lib/api", () => ({
  findingsAPI: {
    listFindings: jest.fn(),
    changeFindingStatus: jest.fn(),
    correctResource: jest.fn(),
  },
}));

const list = findingsAPI.listFindings as jest.Mock;
const changeStatus = findingsAPI.changeFindingStatus as jest.Mock;
const correct = findingsAPI.correctResource as jest.Mock;

const paid: Finding = {
  id: "f1",
  cloud_account_id: "a1",
  resource_pk: "r1",
  resource_type: "ebs_volume",
  control_id: "AWS-14",
  title_en: "Unattached EBS volume",
  title_fr: "Volume EBS non attaché",
  action_type: "delete",
  finding_category: "idle_resource",
  severity: "low",
  environment: "prod",
  environment_locked: false,
  status: "open",
  snoozed_until: null,
  ignore_reason: null,
  monthly_saving: "25.0000",
  currency: "USD",
  priority_score: "30.0000",
  first_seen_at: "2027-01-10T08:00:00",
  last_seen_at: "2027-01-10T08:00:00",
  resolved_at: null,
  redacted: false,
  resource_identifier: "vol-0abc",
  resource_name: null,
  region: "eu-west-3",
  owner: "ops",
  owner_locked: false,
  monthly_cost: "25.0000",
  evidence: {},
  fix_guidance: {},
};

const free: Finding = {
  ...paid,
  redacted: true,
  resource_identifier: null,
  region: null,
  owner: null,
  owner_locked: null,
  monthly_cost: null,
  evidence: null,
  fix_guidance: null,
};

function show(ui: ReactElement, locale: "en" | "fr" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "fr" ? fr : en}>
      {ui}
    </NextIntlClientProvider>
  );
}

function card(finding: Finding, locale: "en" | "fr" = "en") {
  const onStatusChanged = jest.fn();
  const onResourceCorrected = jest.fn();
  show(
    <FindingCard
      finding={finding}
      onStatusChanged={onStatusChanged}
      onResourceCorrected={onResourceCorrected}
    />,
    locale
  );
  return { onStatusChanged, onResourceCorrected };
}

const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  list.mockReset();
  changeStatus.mockReset().mockResolvedValue(paid);
  correct.mockReset().mockResolvedValue({});
});

describe("FindingCard", () => {
  it("shows status, environment and owner, in French too", () => {
    card(paid, "fr");

    expect(screen.getByRole("heading", { name: "Volume EBS non attaché" })).toBeInTheDocument();
    expect(screen.getByText("Ouvert")).toBeInTheDocument();
    expect(screen.getByRole("combobox")).toHaveValue("prod");
    expect(screen.getByRole("textbox", { name: "Responsable" })).toHaveValue("ops");
  });

  it("does not ignore without a reason", async () => {
    const { onStatusChanged } = card(paid);

    click("Ignore");
    click("Confirm");
    expect(screen.getByRole("alert")).toHaveTextContent(en.findings.reasonRequired);
    expect(changeStatus).not.toHaveBeenCalled();

    fireEvent.change(screen.getByPlaceholderText(en.findings.ignoreReasonPlaceholder), {
      target: { value: " kept for audits " },
    });
    click("Confirm");
    await waitFor(() => expect(onStatusChanged).toHaveBeenCalled());
    expect(changeStatus.mock.calls[0]).toEqual([
      "f1",
      { status: "ignored", reason: "kept for audits", snoozed_until: undefined },
    ]);
  });

  it("snoozes to a future date", async () => {
    const { onStatusChanged } = card(paid);

    click("Snooze");
    expect(changeStatus).not.toHaveBeenCalled();
    click("Confirm");

    await waitFor(() => expect(onStatusChanged).toHaveBeenCalled());
    const change = changeStatus.mock.calls[0][1];
    expect(change.status).toBe("snoozed");
    expect(new Date(change.snoozed_until).getTime()).toBeGreaterThan(Date.now());
  });

  it("corrects the environment and the owner of the resource", async () => {
    const { onResourceCorrected } = card(paid);

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "dev" } });
    await waitFor(() => expect(onResourceCorrected).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "data team" } });
    click("Save");
    await waitFor(() => expect(onResourceCorrected).toHaveBeenCalledTimes(2));

    expect(correct.mock.calls).toEqual([
      ["r1", { environment: "dev" }],
      ["r1", { owner: "data team" }],
    ]);
  });

  it("reports a refused change", async () => {
    changeStatus.mockRejectedValue(new Error("Your role cannot change findings."));
    const { onStatusChanged } = card(paid);

    click("Acknowledge");

    expect(await screen.findByRole("alert")).toHaveTextContent("Your role cannot change findings.");
    expect(onStatusChanged).not.toHaveBeenCalled();
  });

  it("is read only on the free plan", () => {
    card(free);

    expect(screen.getByRole("combobox")).toBeDisabled();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("offers no action on a resolved finding", () => {
    card({ ...paid, status: "resolved" });

    expect(screen.queryByRole("button", { name: "Reopen" })).not.toBeInTheDocument();
    expect(screen.getByText(en.findings.resolvedNote)).toBeInTheDocument();
  });
});

describe("FindingsPage", () => {
  const page = (items: Finding[], total: number, offset = 0) => ({
    items,
    total,
    limit: 25,
    offset,
    redacted: items.some((item) => item.redacted),
  });

  it("tells a free user what is withheld", async () => {
    list.mockResolvedValue(page([free], 1));
    show(<FindingsPage />);

    expect(await screen.findByText(en.findings.redactedNotice)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/pricing");
  });

  it("steps back when the last finding of a page is handled", async () => {
    let handled = false;
    list.mockImplementation(async ({ offset }: { offset: number }) => {
      if (offset === 0) return page([paid], handled ? 25 : 26);
      return handled ? page([], 25, offset) : page([{ ...paid, id: "last" }], 26, offset);
    });
    changeStatus.mockImplementation(async () => {
      handled = true;
      return paid;
    });
    show(<FindingsPage />);

    await screen.findByText("26 findings");
    click("Next");
    await waitFor(() => expect(screen.getByRole("button", { name: "Next" })).toBeDisabled());
    await waitFor(() => expect(screen.getByRole("button", { name: "Previous" })).toBeEnabled());
    click("Acknowledge");

    expect(await screen.findByText("25 findings")).toBeInTheDocument();
    expect(screen.queryByText(en.findings.empty)).not.toBeInTheDocument();
    expect(list.mock.calls.at(-1)[0].offset).toBe(0);
  });

  it("drops the late answer of the previous tab", async () => {
    let answerActive: (value: unknown) => void = () => undefined;
    list.mockImplementation(({ status }: { status: string[] }) =>
      status.includes("open")
        ? new Promise((resolve) => (answerActive = resolve))
        : Promise.resolve(page([], 0))
    );
    show(<FindingsPage />);

    fireEvent.click(screen.getByRole("tab", { name: "Ignored" }));
    await screen.findByText(en.findings.empty);
    answerActive(page([paid], 1));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.queryByText("Unattached EBS volume")).not.toBeInTheDocument();
  });
});
