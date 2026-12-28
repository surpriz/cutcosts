import "@testing-library/jest-dom";
import { fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import * as azureModule from "../AzureConnect";
import { AzureConsentReturn } from "../AzureConsentReturn";
import { accountsAPI } from "@/lib/api";
import { azureExclusions, azureIsReadOnly } from "@/lib/security/azure-transparency";
import { AZURE_ROLE } from "@/lib/security/facts";

let query = "";
jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn() }),
  useSearchParams: () => new URLSearchParams(query),
}));
jest.mock("@/lib/api", () => ({
  accountsAPI: { startAzure: jest.fn(), sendAzureConsent: jest.fn(), verifyAzure: jest.fn() },
}));
jest.mock("@/stores/useAccountStore", () => ({
  useAccountStore: () => ({ fetchAccounts: jest.fn() }),
}));

const SUBSCRIPTION = "11111111-2222-3333-4444-555555555555";
const CONSENT_URL = "https://login.microsoftonline.com/organizations/v2.0/adminconsent";
const DEPLOY_URL = "https://portal.azure.com/#create/Microsoft.Template/uri/x";
const pending = {
  account: { id: "a1", account_identifier: SUBSCRIPTION },
  consent_url: CONSENT_URL,
  deploy_url: null as string | null,
};
const startAzure = accountsAPI.startAzure as jest.Mock;
const sendAzureConsent = accountsAPI.sendAzureConsent as jest.Mock;
const text = en.azureConnect;

function show(node: React.ReactNode, messages: typeof en = en, locale = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={messages}>
      {node}
    </NextIntlClientProvider>
  );
}

beforeEach(() => {
  query = "";
  startAzure.mockReset().mockResolvedValue(pending);
  sendAzureConsent.mockReset().mockResolvedValue({ ...pending, deploy_url: DEPLOY_URL });
});

describe("Azure connection", () => {
  const initial = { subscriptionId: SUBSCRIPTION, accountName: "Prod" };

  it("shows the transparency screen first, also when resuming", () => {
    show(<azureModule.AzureConnect onClose={jest.fn()} initial={initial} />);
    expect(screen.getByText(en.azureTransparency.neverTitle)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(Object.keys(azureModule)).not.toContain("AzureConnectForm");
  });

  it("asks for no secret and leads to the Microsoft consent", async () => {
    const { container } = show(
      <azureModule.AzureConnect onClose={jest.fn()} initial={initial} />
    );
    fireEvent.click(screen.getByRole("button", { name: en.azureTransparency.continue }));
    expect(container.querySelector("input[type=password]")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: text.start }));

    expect(await screen.findByRole("link", { name: text.consent })).toHaveAttribute(
      "href",
      CONSENT_URL
    );
    expect(screen.queryByRole("link", { name: text.deploy })).not.toBeInTheDocument();
    expect(startAzure).toHaveBeenCalledWith({
      subscription_id: SUBSCRIPTION,
      account_name: "Prod",
      regions: undefined,
    });
  });

  it("says the old secret is gone once a legacy account is reconnected", async () => {
    (accountsAPI.verifyAzure as jest.Mock).mockResolvedValue({});
    const account = { ...pending.account, connection_method: "legacy_keys" };
    show(
      <azureModule.AzureRoleSteps
        start={{ ...pending, account } as never}
        deployUrl={DEPLOY_URL}
        onClose={jest.fn()}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: text.verify }));
    expect(await screen.findByRole("status")).toHaveTextContent(text.reconnected);
  });

  it("refuses a malformed subscription id without calling the API", () => {
    show(
      <azureModule.AzureConnect
        onClose={jest.fn()}
        initial={{ ...initial, subscriptionId: "prod" }}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: en.azureTransparency.continue }));
    fireEvent.click(screen.getByRole("button", { name: text.start }));
    expect(screen.getByRole("alert")).toHaveTextContent(text.subscriptionIdInvalid);
    expect(startAzure).not.toHaveBeenCalled();
  });
});

describe("wrong subscription id", () => {
  it("explains the mix-up with the tenant id", async () => {
    startAzure.mockRejectedValue(Object.assign(new Error("raw"), { status: 404 }));
    show(
      <azureModule.AzureConnect
        onClose={jest.fn()}
        initial={{ subscriptionId: SUBSCRIPTION, accountName: "Prod" }}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: en.azureTransparency.continue }));
    fireEvent.click(screen.getByRole("button", { name: text.start }));
    expect(await screen.findByRole("alert")).toHaveTextContent(text.subscriptionUnknown);
  });
});

describe("return from Microsoft", () => {
  it("sends the consent once and offers the role to deploy", async () => {
    query = "admin_consent=True&tenant=t1&state=s1";
    show(<AzureConsentReturn />);
    expect(await screen.findByRole("link", { name: text.deploy })).toHaveAttribute(
      "href",
      DEPLOY_URL
    );
    expect(sendAzureConsent).toHaveBeenCalledTimes(1);
    expect(sendAzureConsent).toHaveBeenCalledWith({ tenant: "t1", state: "s1" });
  });

  it("treats an error as a refusal even with admin_consent=True", () => {
    query = "error=access_denied&error_description=EVIL&admin_consent=True&tenant=t1&state=s1";
    show(<AzureConsentReturn />);
    expect(screen.getByRole("alert")).toHaveTextContent(text.return.refused);
    expect(screen.queryByText(/EVIL/)).not.toBeInTheDocument();
    expect(sendAzureConsent).not.toHaveBeenCalled();
  });
});

describe("Azure permissions shown to the customer", () => {
  it("shows every excluded operation, each in a named category", () => {
    const groups = azureExclusions();
    expect(groups.flatMap(([, list]) => list).sort()).toEqual([...AZURE_ROLE.notActions].sort());
    expect(groups.map(([name]) => name)).toEqual(["logs", "keys", "images", "code", "deployments"]);
  });

  it("claims read-only only while it is true", () => {
    expect(azureIsReadOnly()).toBe(true);
    expect(azureIsReadOnly(["*/read", "Microsoft.Support/*"])).toBe(false);
  });

  it.each([
    ["en", en],
    ["fr", fr as typeof en],
  ])("renders in %s with every operation", (locale, messages) => {
    const { container } = show(
      <azureModule.AzureConnect onClose={jest.fn()} />,
      messages,
      locale
    );
    for (const operation of AZURE_ROLE.notActions) {
      expect(container).toHaveTextContent(operation);
    }
  });
});
