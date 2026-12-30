import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import { APIError, authAPI, chatChannelsAPI, notificationsAPI } from "@/lib/api";
import type { NotificationSettings } from "@/types/notifications";
import { AlertLink } from "../AlertLink";
import { AlertSettings } from "../AlertSettings";

jest.mock("@/lib/api", () => ({
  APIError: class extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
  authAPI: { getCurrentUser: jest.fn(), setScanEmails: jest.fn() },
  chatChannelsAPI: { list: jest.fn() },
  notificationsAPI: {
    settings: jest.fn(),
    updatePreferences: jest.fn(),
    createRule: jest.fn(),
    deleteRule: jest.fn(),
    resendConfirmation: jest.fn(),
    confirm: jest.fn(),
    unsubscribe: jest.fn(),
  },
}));

const api = notificationsAPI as jest.Mocked<typeof notificationsAPI>;
const auth = authAPI as jest.Mocked<typeof authAPI>;

const SETTINGS: NotificationSettings = {
  available: true,
  can_edit_rules: true,
  preferences: { new_findings: true, snooze_expired: true, weekly_digest: true, locale: "en" },
  rules: [
    { id: "1", match: "payments", address: "a@b.example", status: "pending", is_member: false, channel: "email" },
  ],
  known_owners: ["platform"],
};

const show = (ui: ReactElement, locale: "en" | "fr" = "en") =>
  render(
    <NextIntlClientProvider locale={locale} messages={locale === "fr" ? fr : en}>
      {ui}
    </NextIntlClientProvider>
  );

beforeEach(() => {
  jest.resetAllMocks();
  api.settings.mockResolvedValue(SETTINGS);
  (chatChannelsAPI.list as jest.Mock).mockResolvedValue({
    available: false,
    can_edit: true,
    services: [],
    channels: [],
  });
  auth.getCurrentUser.mockResolvedValue({ email_scan_notifications: false } as never);
});

describe("AlertSettings", () => {
  it("shows the stored choices and saves a change", async () => {
    api.updatePreferences.mockResolvedValue({ ...SETTINGS.preferences, weekly_digest: false });
    show(<AlertSettings />);

    const weekly = await screen.findByRole("switch", { name: "Weekly summary" });
    expect(screen.getByRole("switch", { name: "End of each scan" })).not.toBeChecked();
    fireEvent.click(weekly);

    await waitFor(() => expect(weekly).not.toBeChecked());
    expect(api.updatePreferences).toHaveBeenCalledWith({ weekly_digest: false });
  });

  it("puts a choice back when it was not saved", async () => {
    auth.setScanEmails.mockRejectedValue(new Error("down"));
    show(<AlertSettings />);

    const scan = await screen.findByRole("switch", { name: "End of each scan" });
    fireEvent.click(scan);

    expect(await screen.findByRole("alert")).toHaveTextContent("not saved");
    expect(scan).not.toBeChecked();
  });

  it("adds a rule in the language of the page and explains a refusal", async () => {
    api.createRule.mockRejectedValueOnce(new APIError(422, "address_declined"));
    api.createRule.mockResolvedValueOnce({
      id: "2",
      match: "platform",
      address: "c@d.example",
      status: "pending",
      is_member: false,
      channel: "email",
    });
    show(<AlertSettings />, "fr");
    fireEvent.change(await screen.findByLabelText("Responsable ou équipe"), {
      target: { value: "platform" },
    });
    fireEvent.change(screen.getByLabelText("Adresse e-mail"), { target: { value: "c@d.example" } });
    const add = screen.getByRole("button", { name: "Ajouter la règle" });

    fireEvent.click(add);
    expect(await screen.findByRole("alert")).toHaveTextContent("ne pas recevoir vos alertes");
    fireEvent.click(add);

    expect(await screen.findByText(/c@d\.example/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(api.createRule).toHaveBeenLastCalledWith({
      match: "platform",
      address: "c@d.example",
      locale: "fr",
    });
  });

  it("lets a free plan withdraw an address but not add one", async () => {
    api.settings.mockResolvedValue({ ...SETTINGS, available: false, known_owners: [] });
    api.deleteRule.mockResolvedValue(undefined);
    show(<AlertSettings />);

    expect(await screen.findByRole("link", { name: "View plans" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add the rule" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Delete the rule for payments/ }));

    expect(await screen.findByText("No rule yet.")).toBeInTheDocument();
  });

  it("gives a viewer nothing to change in the rules", async () => {
    api.settings.mockResolvedValue({ ...SETTINGS, can_edit_rules: false });
    show(<AlertSettings />);

    expect(await screen.findByText(/Only an owner or an admin/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});

describe("AlertLink", () => {
  it("does nothing until the button is clicked", async () => {
    api.confirm.mockResolvedValue(undefined);
    show(<AlertLink kind="confirm" token="t" />);
    expect(api.confirm).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Yes, send them to me" }));

    expect(await screen.findByRole("status")).toHaveTextContent("next alerts");
    expect(api.confirm).toHaveBeenCalledWith("t");
  });

  it("stops one kind of email, or all of them", async () => {
    api.unsubscribe.mockResolvedValue(undefined);
    show(<AlertLink kind="unsubscribe" token="t" />);

    fireEvent.click(screen.getByRole("button", { name: "Stop all alerts" }));

    expect(await screen.findByRole("status")).toHaveTextContent("any alert");
    expect(api.unsubscribe).toHaveBeenCalledWith("t", true);
  });

  it("says when the link is bad", async () => {
    api.confirm.mockRejectedValue(new APIError(400, "Expired link"));
    show(<AlertLink kind="confirm" token="old" />, "fr");

    fireEvent.click(screen.getByRole("button"));

    expect(await screen.findByRole("alert")).toHaveTextContent("Ce lien ne fonctionne pas");
  });
});
