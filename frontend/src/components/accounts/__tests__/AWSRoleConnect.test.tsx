import "@testing-library/jest-dom";
import { fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import * as roleConnectModule from "../AWSRoleConnect";
import { accountsAPI } from "@/lib/api";
import { AWS_ROLE } from "@/lib/security/facts";
import {
  NEVER_CATEGORIES,
  READ_CATEGORIES,
  groupByCategory,
  isReadOnly,
  serviceOf,
} from "@/lib/security/transparency";

jest.mock("@/lib/api", () => ({
  accountsAPI: { startAwsRole: jest.fn(), verifyAwsRole: jest.fn() },
}));
jest.mock("@/stores/useAccountStore", () => ({
  useAccountStore: () => ({ fetchAccounts: jest.fn() }),
}));

const { AWSRoleConnect } = roleConnectModule;
const startAwsRole = accountsAPI.startAwsRole as jest.Mock;
const LAUNCH_URL = "https://eu-west-3.console.aws.amazon.com/cloudformation/home#/stacks/quickcreate";
const pending = { accountId: "123456789012", accountName: "Production" };

function renderConnect({ messages = en, locale = "en", initial, onClose = jest.fn() }: {
  messages?: typeof en;
  locale?: string;
  initial?: typeof pending;
  onClose?: () => void;
} = {}) {
  return render(
    <NextIntlClientProvider locale={locale} messages={messages}>
      <AWSRoleConnect onClose={onClose} initial={initial} />
    </NextIntlClientProvider>
  );
}

const button = (name: string) => screen.queryByRole("button", { name });
const launchLink = () => screen.queryByRole("link", { name: en.awsRole.launch });

function expectOnlyTheTransparencyScreen() {
  expect(screen.getByRole("heading", { name: en.awsTransparency.title })).toBeInTheDocument();
  expect(launchLink()).not.toBeInTheDocument();
  expect(button(en.awsRole.start)).not.toBeInTheDocument();
  expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  expect(startAwsRole).not.toHaveBeenCalled();
}

beforeEach(() => {
  startAwsRole.mockReset().mockResolvedValue({
    account: { id: "a1", account_identifier: pending.accountId, role_arn: null },
    external_id: "x".repeat(43),
    launch_url: LAUNCH_URL,
    template_url: null,
    cutcosts_principal_arn: null,
    role_name: "CutCostsReadOnlyRole",
  });
});

describe("AWS connection gate", () => {
  it("shows only the transparency screen first", () => {
    renderConnect();
    expectOnlyTheTransparencyScreen();
  });

  it("shows it again when resuming a pending connection", () => {
    renderConnect({ initial: pending });
    expectOnlyTheTransparencyScreen();
  });

  it("reaches the CloudFormation launch only after the screen", async () => {
    renderConnect({ initial: pending });
    fireEvent.click(button(en.awsTransparency.continue)!);
    expect(launchLink()).not.toBeInTheDocument();
    fireEvent.click(button(en.awsRole.start)!);
    expect(await screen.findByRole("link", { name: en.awsRole.launch })).toHaveAttribute(
      "href",
      LAUNCH_URL
    );
  });

  it("shows a refused verification next to the button, and how to fix an existing stack", async () => {
    (accountsAPI.verifyAwsRole as jest.Mock).mockRejectedValue(new Error("AccessDenied"));
    renderConnect({ initial: pending });
    fireEvent.click(button(en.awsTransparency.continue)!);
    fireEvent.click(button(en.awsRole.start)!);
    const verify = await screen.findByRole("button", { name: en.awsRole.verify });
    fireEvent.click(verify);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("AccessDenied");
    expect(alert.nextElementSibling).toContainElement(button(en.awsRole.verify));
    expect(screen.getByText(en.awsRole.stackExists.title)).toBeInTheDocument();
  });

  it("closes without starting anything on cancel", () => {
    const onClose = jest.fn();
    renderConnect({ onClose });
    fireEvent.click(button(en.awsRole.cancel)!);
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(startAwsRole).not.toHaveBeenCalled();
  });

  it("does not export the form that holds the launch link", () => {
    expect(Object.keys(roleConnectModule)).toEqual(["AWSRoleConnect"]);
  });
});

describe("transparency screen content", () => {
  it.each([
    ["en", en],
    ["fr", fr],
  ])("lists every permission of the role in %s", (locale, messages) => {
    const onError = jest.spyOn(console, "error").mockImplementation(() => {});
    renderConnect({ locale, messages });
    for (const action of [...AWS_ROLE.allow, ...AWS_ROLE.deny]) {
      expect(screen.getByText(action)).toBeInTheDocument();
    }
    expect(screen.getByText(messages.awsTransparency.readsTitle)).toBeInTheDocument();
    expect(screen.getByText(messages.awsTransparency.neverTitle)).toBeInTheDocument();
    expect(screen.getByText(messages.awsTransparency.never.write.title)).toBeInTheDocument();
    // next-intl reports a missing translation through console.error.
    expect(onError).not.toHaveBeenCalled();
    onError.mockRestore();
  });

  it("names a category for every AWS service in the template", () => {
    const missing = [
      ...AWS_ROLE.allow.filter((action) => !READ_CATEGORIES[serviceOf(action)]),
      ...AWS_ROLE.deny.filter((action) => !NEVER_CATEGORIES[serviceOf(action)]),
    ];
    expect(missing).toEqual([]);
  });

  it("still shows an action nobody has categorised", () => {
    expect(groupByCategory(["new:GetThing", "ce:GetCostForecast"], READ_CATEGORIES)).toEqual([
      ["costs", ["ce:GetCostForecast"]],
      ["other", ["new:GetThing"]],
    ]);
  });

  it("only claims read-only when it is true", () => {
    expect(isReadOnly(AWS_ROLE.allow)).toBe(true);
    expect(isReadOnly(["ec2:TerminateInstances"])).toBe(false);
    expect(isReadOnly(["s3:Get*"])).toBe(false);
  });
});
