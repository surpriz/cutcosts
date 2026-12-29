import "@testing-library/jest-dom";
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import fr from "../../../../messages/fr.json";
import { accountsAPI } from "@/lib/api";
import { ScanIssueNotice } from "../ScanIssueNotice";

jest.mock("@/lib/api", () => ({ accountsAPI: { awsRoleUpdate: jest.fn() } }));
const awsRoleUpdate = accountsAPI.awsRoleUpdate as jest.Mock;
const TEMPLATE = "https://templates.example/cutcosts-readonly-role-v3.yaml";

beforeEach(() => {
  awsRoleUpdate.mockReset().mockResolvedValue({
    console_url: "https://eu-north-1.console.aws.amazon.com/cloudformation/home",
    template_url: TEMPLATE,
    stack_name: "CutCostsReadOnly",
  });
});

const show = (status: string, error_message: string | null) =>
  render(
    <NextIntlClientProvider locale="fr" messages={fr}>
      <ScanIssueNotice scan={{ status, error_message, cloud_account_id: "acc-1" } as never} />
    </NextIntlClientProvider>
  );

it("does not call a completed scan a failure", () => {
  show("completed", "Controls that could not run: AWS-12 (AccessDeniedException)");
  expect(screen.getByText("Scan terminé, sauf 1 contrôle")).toBeInTheDocument();
  expect(screen.getByText(fr.scanIssue.denied)).toBeInTheDocument();
  expect(screen.queryByText(fr.scanIssue.failed)).not.toBeInTheDocument();
});

it("names Azure when Azure is the one that refused", () => {
  show("completed", "Controls that could not run: AZ-05 (AuthorizationFailed)");
  expect(screen.getByText("Scan terminé, sauf 1 contrôle")).toBeInTheDocument();
  expect(screen.getByText(fr.scanIssue.deniedAzure)).toBeInTheDocument();
  expect(screen.queryByText(fr.scanIssue.denied)).not.toBeInTheDocument();
});

it("counts Azure refusals and checks left out on purpose together", () => {
  show(
    "completed",
    "Controls that could not run: AZ-05 (AuthorizationFailed) Not checked, because it would need keys or access to your data: AKS workloads, file shares."
  );
  expect(screen.getByText("Scan terminé, sauf 3 contrôles")).toBeInTheDocument();
  expect(screen.getByText(fr.scanIssue.resultsStand)).toBeInTheDocument();
  expect(screen.getByText(fr.scanIssue.leftOut)).toBeInTheDocument();
});

it("still reports a scan that failed", () => {
  show("failed", "boom");
  expect(screen.getByText(fr.scanIssue.failed)).toBeInTheDocument();
});

it("shows nothing when all went well", () => {
  expect(show("completed", null).container).toBeEmptyDOMElement();
});

it("shows how to update a role that is out of date", async () => {
  show("completed", "Controls that could not run: AWS-20 (AccessDeniedException)");
  expect(screen.getByText("Scan terminé, sauf 1 contrôle")).toBeInTheDocument();
  expect(await screen.findByText(TEMPLATE)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: fr.scanIssue.roleUpdate.open })).toHaveAttribute(
    "href",
    expect.stringContaining("console.aws.amazon.com/cloudformation")
  );
  expect(awsRoleUpdate).toHaveBeenCalledWith("acc-1");
});

it("shows it for the Lambda secrets check too", async () => {
  show("completed", "Controls that could not run: AWS-12 (AccessDeniedException)");
  expect(await screen.findByText(TEMPLATE)).toBeInTheDocument();
});

it.each([
  "Controls that could not run: AWS-20 (Throttling), AWS-03 (AccessDeniedException)",
  "Controls that could not run: AWS-12 (CustomerManagedKey)",
])("does not blame the role for something else: %s", (message) => {
  show("completed", message);
  expect(awsRoleUpdate).not.toHaveBeenCalled();
});

it("explains a function encrypted with the customer's key", () => {
  show("completed", "Controls that could not run: AWS-12 (CustomerManagedKey)");
  expect(screen.getByText(fr.scanIssue.customerKey)).toBeInTheDocument();
});

it("explains in plain words a scan interrupted on our side", () => {
  // Written by backend/app/services/interrupted_scans.py.
  show("failed", "Interrupted on our side before the end. Please run the scan again.");
  expect(screen.getByText(fr.scanIssue.interrupted)).toBeInTheDocument();
});

it("counts the azure checks left out, and does not vouch for the others", () => {
  show(
    "completed",
    "Not checked, because it would need keys or access to your data: file shares, storage accounts."
  );
  expect(screen.getByText("Scan terminé, sauf 2 contrôles")).toBeInTheDocument();
  expect(screen.getByText(fr.scanIssue.leftOut)).toBeInTheDocument();
  expect(screen.queryByText(fr.scanIssue.resultsStand)).not.toBeInTheDocument();
});

it("says how to reconnect when the azure role is gone", () => {
  show(
    "failed",
    "CutCosts has no access to this subscription. The role is missing or was removed"
  );
  expect(screen.getByText(fr.scanIssue.azureRefused)).toBeInTheDocument();
});
