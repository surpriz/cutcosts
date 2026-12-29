import "@testing-library/jest-dom";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import FindingsPage from "@/app/dashboard/findings/page";
import { FindingCard } from "../FindingCard";
import { PriorityActions } from "../PriorityActions";
import { demoAPI, findingsAPI, scansAPI } from "@/lib/api";
import type { ActionPage, PriorityAction } from "@/types/actions";
import type { Finding, FindingDetail, FindingPreview } from "@/types/findings";

jest.mock("@/lib/api", () => ({
  findingsAPI: {
    listFindings: jest.fn(),
    listPriorityActions: jest.fn(),
    scoreHistory: jest.fn().mockResolvedValue({ redacted: true, points: [], change: null }),
    changeFindingStatus: jest.fn(),
    correctResource: jest.fn(),
  },
  demoAPI: { listFindings: jest.fn(), listPriorityActions: jest.fn() },
  scansAPI: { list: jest.fn().mockResolvedValue([]) },
}));

const list = findingsAPI.listFindings as jest.Mock;
const actions = findingsAPI.listPriorityActions as jest.Mock;
const changeStatus = findingsAPI.changeFindingStatus as jest.Mock;
const correct = findingsAPI.correctResource as jest.Mock;

const paid: FindingDetail = {
  id: "f1",
  cloud_account_id: "a1",
  provider: "aws",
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

const free: FindingPreview = {
  id: "f1",
  cloud_account_id: "a1",
  provider: "aws",
  resource_type: "ebs_volume",
  control_id: "AWS-14",
  title_en: "Unattached EBS volume",
  title_fr: "Volume EBS non attaché",
  action_type: "delete",
  finding_category: "idle_resource",
  severity: "low",
  environment: "prod",
  status: "open",
  snoozed_until: null,
  monthly_saving: "25.0000",
  currency: "USD",
  priority_score: "30.0000",
  first_seen_at: "2027-01-10T08:00:00",
  last_seen_at: "2027-01-10T08:00:00",
  resolved_at: null,
  redacted: true,
  resource_identifier: "••••••••",
};

function show(ui: ReactElement, locale: "en" | "fr" = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "fr" ? fr : en}>
      {ui}
    </NextIntlClientProvider>,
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
    locale,
  );
  return { onStatusChanged, onResourceCorrected };
}

const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  list.mockReset();
  actions.mockReset();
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

  it("shows an unassigned owner as an empty field, not as a raw value", () => {
    card({ ...paid, owner: "unassigned" }, "fr");

    const field = screen.getByRole("textbox", { name: "Responsable" });
    expect(field).toHaveValue("");
    expect(field).toHaveAttribute("placeholder", "Non attribué");
    expect(screen.getByRole("button", { name: "Enregistrer" })).toBeDisabled();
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
    expect(screen.getByText("••••••••")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("offers no action on a resolved finding", () => {
    card({ ...paid, status: "resolved" });

    expect(screen.queryByRole("button", { name: "Reopen" })).not.toBeInTheDocument();
    expect(screen.getByText(en.findings.resolvedNote)).toBeInTheDocument();
  });
});

const action = (finding: Finding, extra: Partial<PriorityAction> = {}): PriorityAction => ({
  finding,
  closes: [],
  monthly_saving: "20.00",
  currency: "EUR",
  priority_score: "30",
  ...extra,
});

const actionPage = (items: PriorityAction[], extra: Partial<ActionPage> = {}): ActionPage => ({
  items,
  total: items.length,
  limit: 25,
  offset: 0,
  redacted: items.some((item) => item.finding.redacted),
  hidden: 0,
  health_score: {
    score: 72,
    risk_penalty: "10.00",
    waste_penalty: "18.00",
    partial: false,
    checks_incomplete: false,
    date: "2027-01-11",
  },
  currency: "EUR",
  total_monthly_saving: "412.00",
  total_monthly_waste: "300.00",
  saving_by_resource_type: [
    { resource_type: "ebs_volume", findings: 2, monthly_saving: "300.00" },
    { resource_type: "ec2_instance", findings: 1, monthly_saving: "112.00" },
  ],
  flaws_by_severity: { critical: 1, high: 0, medium: 2, low: 0 },
  fx_date: "2027-01-08",
  ...extra,
});

const guidance = {
  summary_en: "Delete the volume vol-0abc.",
  summary_fr: "Supprimer le volume vol-0abc.",
  why_en: "Nobody uses it.",
  why_fr: "Personne ne s'en sert.",
  cli: "aws ec2 delete-volume --volume-id vol-0abc",
  reversible: false,
  prerequisites: ["Create a snapshot first"],
};

describe("Priority actions page", () => {
  it("says what to do, what it brings and which flaw it closes, in French too", async () => {
    const both = action(
      { ...paid, fix_guidance: guidance },
      {
        closes: [
          {
            control_id: "AWS-11",
            title_en: "Unencrypted EBS volume or RDS database",
            title_fr: "Volume EBS ou base RDS non chiffré",
            severity: "medium",
          },
        ],
      },
    );
    actions.mockResolvedValue(actionPage([both]));
    show(<FindingsPage />, "fr");

    expect(
      await screen.findByRole("heading", { name: "Supprimer le volume vol-0abc." }),
    ).toBeInTheDocument();
    // The organization's currency, not the 25 USD of the cloud bill.
    expect(screen.getByText(/^20,00\s€\/mois$/)).toBeInTheDocument();
    expect(screen.getByText("+ ferme 1 faille")).toBeInTheDocument();
    expect(screen.getByText("critique").closest("li")).toHaveTextContent("1 critique");
    expect(screen.getByText("moyennes").closest("li")).toHaveTextContent("2 moyennes");
    expect(screen.getByText(/Volume EBS ou base RDS non chiffré/)).toBeInTheDocument();
    expect(screen.getByText("Cette action est irréversible.")).toBeInTheDocument();
    expect(screen.getByText("Create a snapshot first")).toBeInTheDocument();
  });

  it("shows the score, the savings and the date of the exchange rate", async () => {
    actions.mockResolvedValue(actionPage([action(paid)]));
    show(<FindingsPage />);

    expect(await screen.findByText("72")).toBeInTheDocument();
    expect(screen.getByText("€412/month")).toBeInTheDocument();
    expect(screen.getByText("Converted at the ECB rate of 1/8/2027")).toBeInTheDocument();
    expect(screen.queryByText(en.priorityActions.score.partial)).not.toBeInTheDocument();
  });

  it("says when the score is partial, and when there is none", async () => {
    const page = actionPage([]);
    actions.mockResolvedValue({
      ...page,
      health_score: { ...page.health_score, partial: true, checks_incomplete: true },
      total_monthly_saving: null,
    });
    const { unmount } = show(<FindingsPage />);
    expect(await screen.findByText(en.priorityActions.score.partial)).toBeInTheDocument();
    expect(screen.getByText(en.priorityActions.score.checksIncomplete)).toBeInTheDocument();
    expect(screen.getByText(en.priorityActions.savings.unknown)).toBeInTheDocument();
    unmount();

    actions.mockResolvedValue(actionPage([], { health_score: null }));
    show(<FindingsPage />);
    expect(await screen.findByText(en.priorityActions.score.none)).toBeInTheDocument();
  });

  it("shows the waste and the savings by type on the free plan, in French too", async () => {
    actions.mockResolvedValue(actionPage([action(free)]));
    show(<FindingsPage />, "fr");

    expect(await screen.findByText(/^Dont 300\s€\/mois gaspillés/)).toBeInTheDocument();
    expect(screen.getByText("Volume EBS · 2 constats")).toBeInTheDocument();
    expect(screen.getByText(/^112,00\s€\/mois$/)).toBeInTheDocument();
  });

  it("tells a free user how many actions are withheld", async () => {
    actions.mockResolvedValue(actionPage([action(free)], { total: 30, hidden: 27 }));
    show(<FindingsPage />);

    expect(await screen.findByText(/^27 more actions are included/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/pricing");
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument();
  });

  it("shows findings while the scan runs, then stops refreshing", async () => {
    jest.useFakeTimers();
    try {
      const scans = scansAPI.list as jest.Mock;
      scans.mockResolvedValueOnce([{ id: "s1", status: "in_progress" }]);
      actions.mockResolvedValueOnce(actionPage([]));
      show(<FindingsPage />);
      expect(await screen.findByText(en.priorityActions.scanning)).toBeInTheDocument();
      expect(screen.getByText(en.priorityActions.emptyScanning)).toBeInTheDocument();

      scans.mockResolvedValueOnce([{ id: "s1", status: "in_progress" }]);
      actions.mockResolvedValue(actionPage([action(paid)]));
      await act(() => jest.advanceTimersByTimeAsync(5000));
      expect(await screen.findByText("1 action")).toBeInTheDocument();
      expect(screen.getByText(en.priorityActions.scanning)).toBeInTheDocument();

      scans.mockResolvedValue([{ id: "s1", status: "completed" }]);
      await act(() => jest.advanceTimersByTimeAsync(5000));
      expect(screen.queryByText(en.priorityActions.scanning)).not.toBeInTheDocument();
      const calls = actions.mock.calls.length;
      await act(() => jest.advanceTimersByTimeAsync(20000));
      expect(actions).toHaveBeenCalledTimes(calls);
    } finally {
      jest.useRealTimers();
    }
  });

  it("steps back when the last action of a page is handled", async () => {
    let handled = false;
    actions.mockImplementation(async (_limit: number, offset: number) => {
      if (offset === 0) return actionPage([action(paid)], { total: handled ? 25 : 26 });
      const last = action({ ...paid, id: "last" });
      return handled ? actionPage([], { total: 25 }) : actionPage([last], { total: 26 });
    });
    changeStatus.mockImplementation(async () => {
      handled = true;
      return paid;
    });
    show(<FindingsPage />);

    await screen.findByText("26 actions");
    click("Next");
    await waitFor(() => expect(screen.getByRole("button", { name: "Next" })).toBeDisabled());
    await waitFor(() => expect(screen.getByRole("button", { name: "Previous" })).toBeEnabled());
    click("Acknowledge");

    expect(await screen.findByText("25 actions")).toBeInTheDocument();
    expect(screen.queryByText(en.priorityActions.empty)).not.toBeInTheDocument();
    expect(actions.mock.calls.at(-1)[1]).toBe(0);
  });

  it("drops the late answer of the previous tab", async () => {
    let answerActive: (value: unknown) => void = () => undefined;
    actions.mockImplementation(() => new Promise((resolve) => (answerActive = resolve)));
    list.mockResolvedValue({ items: [], total: 0, limit: 25, offset: 0, redacted: false });
    show(<FindingsPage />);

    fireEvent.click(screen.getByRole("tab", { name: "Ignored" }));
    await screen.findByText(en.findings.empty);
    answerActive(actionPage([action(paid)]));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.queryByText("Unattached EBS volume")).not.toBeInTheDocument();
  });
});

describe("Public demo", () => {
  const demoActions = demoAPI.listPriorityActions as jest.Mock;

  it("shows the details, changes nothing and never reads the visitor's account", async () => {
    actions.mockClear();
    (scansAPI.list as jest.Mock).mockClear();
    demoActions.mockResolvedValue(actionPage([action({ ...paid, fix_guidance: guidance })]));
    show(<PriorityActions demo />);

    expect(await screen.findByText("aws ec2 delete-volume --volume-id vol-0abc")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    expect(screen.getByRole("combobox")).toBeDisabled();
    expect(screen.getByRole("textbox")).toBeDisabled();
    expect(actions).not.toHaveBeenCalled();
    expect(scansAPI.list).not.toHaveBeenCalled();
  });

  it("says so when no demo was seeded", async () => {
    demoActions.mockRejectedValue(new Error("404"));
    show(<PriorityActions demo />, "fr");
    expect(await screen.findByText(fr.demo.unavailable)).toBeInTheDocument();
  });
});
