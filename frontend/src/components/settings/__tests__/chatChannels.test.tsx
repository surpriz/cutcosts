import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { useState, type ReactElement } from "react";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import { APIError, chatChannelsAPI, notificationsAPI } from "@/lib/api";
import type { ChatChannel, ChatChannels as Data } from "@/types/chatChannels";
import { AlertRules } from "../AlertRules";
import { ChatChannels } from "../ChatChannels";
import { SlackReturn } from "../SlackReturn";

jest.mock("@/lib/api", () => ({
  APIError: class extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
  notificationsAPI: { createRule: jest.fn() },
  chatChannelsAPI: {
    startSlack: jest.fn(),
    finishSlack: jest.fn(),
    connectTeams: jest.fn(),
    update: jest.fn(),
    test: jest.fn(),
    disconnect: jest.fn(),
  },
}));

const api = chatChannelsAPI as jest.Mocked<typeof chatChannelsAPI>;
const SECRET = "https://prod-1.logic.azure.com/workflows/a?sig=verysecret";
const channel = (changes: Partial<ChatChannel> = {}): ChatChannel => ({
  id: "c1",
  service: "slack",
  name: "#costs",
  workspace_name: "Acme",
  status: "connected",
  preferences: { new_findings: true, snooze_expired: true, weekly_digest: false, locale: "en" },
  ...changes,
});
const OPEN: Data = {
  available: true,
  can_edit: true,
  services: ["slack", "teams"],
  channels: [channel()],
};

const wrap = (ui: ReactElement, locale: "en" | "fr" = "en") =>
  render(
    <NextIntlClientProvider locale={locale} messages={locale === "fr" ? fr : en}>
      {ui}
    </NextIntlClientProvider>
  );

function Page({ data, onDisconnected }: { data: Data; onDisconnected: () => void }) {
  const [channels, setChannels] = useState(data.channels);
  return (
    <ChatChannels
      data={{ ...data, channels }}
      onChange={setChannels}
      onDisconnected={onDisconnected}
    />
  );
}

const show = (data: Data = OPEN, locale: "en" | "fr" = "en") => {
  const onDisconnected = jest.fn();
  return { ...wrap(<Page data={data} onDisconnected={onDisconnected} />, locale), onDisconnected };
};

beforeEach(() => jest.resetAllMocks());

describe("ChatChannels", () => {
  it("shows nothing while no service is open", () => {
    const { container } = show({ ...OPEN, services: [], channels: [] });
    expect(container).toBeEmptyDOMElement();
  });

  it("only lets a customer leave when the plan has no chat alert", () => {
    show({ ...OPEN, available: false });
    expect(screen.getByText(/Your plan does not include/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Disconnect #costs" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /test message/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Connect/ })).not.toBeInTheDocument();
  });

  it("connects Teams and forgets the address, even when it is refused", async () => {
    show({ ...OPEN, channels: [] });
    const name = screen.getByLabelText("Name of the channel");
    const url = screen.getByLabelText("Workflow address");
    const submit = () => {
      fireEvent.change(name, { target: { value: "Cloud" } });
      fireEvent.change(url, { target: { value: SECRET } });
      fireEvent.click(screen.getByRole("button", { name: "Connect the Teams channel" }));
    };

    api.connectTeams.mockRejectedValueOnce(new APIError(422, "teams_not_open"));
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/only accepts people/);
    expect(url).toHaveValue("");
    expect(url).toHaveAttribute("type", "password");

    api.connectTeams.mockResolvedValueOnce(channel({ id: "c2", service: "teams", name: "Cloud" }));
    submit();
    expect(await screen.findByRole("button", { name: "Disconnect Cloud" })).toBeInTheDocument();
    expect(api.connectTeams).toHaveBeenLastCalledWith({ name: "Cloud", url: SECRET, locale: "en" });
    expect(url).toHaveValue("");
  });

  it("shows a channel that stopped working after a failed test", async () => {
    api.test.mockRejectedValue(new APIError(502, "channel_gone"));
    show();
    fireEvent.click(screen.getByRole("button", { name: "Send a test message to #costs" }));
    expect(await screen.findByText("Not working")).toBeInTheDocument();
    expect(screen.getByText(/go to the owners of your organization by email/)).toBeInTheDocument();
  });

  it.each([
    ["slack", true, /revoked and erased/],
    ["slack", false, /not revoked at Slack/],
    ["teams", false, /still works until you delete the workflow/],
  ] as const)("says what is left after leaving %s (revoked: %s)", async (service, revoked, text) => {
    api.disconnect.mockResolvedValue({ revoked });
    const { onDisconnected } = show({ ...OPEN, channels: [channel({ service })] });
    fireEvent.click(screen.getByRole("button", { name: "Disconnect #costs" }));
    expect(api.disconnect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Disconnect and erase" }));

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(text));
    expect(onDisconnected).toHaveBeenCalledTimes(1);
  });

  it("saves what a channel receives", async () => {
    api.update.mockResolvedValue(
      channel({ preferences: { ...channel().preferences, weekly_digest: true } })
    );
    show();
    fireEvent.click(screen.getByRole("checkbox", { name: "Weekly summary" }));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Weekly summary" })).toBeChecked());
    expect(api.update).toHaveBeenCalledWith("c1", { weekly_digest: true });
  });

  it("is translated", () => {
    show(OPEN, "fr");
    expect(screen.getByRole("heading", { name: "Slack et Teams" })).toBeInTheDocument();
  });
});

it("routes an owner to a channel, without an address", async () => {
  const createRule = notificationsAPI.createRule as jest.Mock;
  createRule.mockResolvedValue({ id: "r1" });
  wrap(
    <AlertRules
      rules={[]}
      knownOwners={[]}
      canEdit
      canAdd
      channels={[channel()]}
      onChange={jest.fn()}
    />
  );
  fireEvent.change(screen.getByLabelText("Owner or team"), { target: { value: "payments" } });
  fireEvent.change(screen.getByLabelText("Send to"), { target: { value: "c1" } });
  expect(screen.queryByRole("textbox", { name: "Email address" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Add the rule" }));
  await waitFor(() =>
    expect(createRule).toHaveBeenCalledWith({ match: "payments", locale: "en", channel_id: "c1" })
  );
});

describe("SlackReturn", () => {
  it("finishes once and takes the code out of the address", async () => {
    window.history.replaceState({}, "", "/dashboard/settings/slack?code=c0de&state=st");
    api.finishSlack.mockResolvedValue(channel());
    wrap(<SlackReturn />);
    expect(await screen.findByText(/#costs is connected/)).toBeInTheDocument();
    expect(api.finishSlack.mock.calls).toEqual([["c0de", "st", "en"]]);
    expect(window.location.search).toBe("");
  });

  it("says that a refusal saved nothing", async () => {
    window.history.replaceState({}, "", "/dashboard/settings/slack?error=access_denied");
    wrap(<SlackReturn />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Nothing was saved/);
    expect(api.finishSlack).not.toHaveBeenCalled();
  });
});
