import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import { APIError, serviceTokensAPI } from "@/lib/api";
import type { ServiceTokens } from "@/types/serviceTokens";
import { ConnectedServices } from "../ConnectedServices";

jest.mock("@/lib/api", () => ({
  APIError: class extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
  serviceTokensAPI: { list: jest.fn(), add: jest.fn(), replace: jest.fn(), revoke: jest.fn() },
}));

const api = serviceTokensAPI as jest.Mocked<typeof serviceTokensAPI>;
const TOKEN = "xoxb-very-secret-value-9c1d";
const SLACK = {
  id: "1",
  service: "slack" as const,
  last_four: "4f2a",
  created_at: "2026-12-30T10:00:00",
  rotated_at: null,
  last_used_at: null,
};
const LIST: ServiceTokens = { can_write: true, services: ["slack", "openai"], tokens: [SLACK] };

const show = (locale: "en" | "fr" = "en") =>
  render(
    <NextIntlClientProvider locale={locale} messages={locale === "fr" ? fr : en}>
      <ConnectedServices />
    </NextIntlClientProvider>
  );

beforeEach(() => {
  jest.resetAllMocks();
  api.list.mockResolvedValue(LIST);
});

it("shows the last four characters and adds a token for a service not connected yet", async () => {
  api.add.mockResolvedValue({ ...SLACK, id: "2", service: "openai", last_four: "9c1d" });
  show();

  expect(await screen.findByText("4f2a")).toBeInTheDocument();
  expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["OpenAI"]);
  const field = screen.getByLabelText("Token");
  expect(field).toHaveAttribute("type", "password");
  fireEvent.change(field, { target: { value: TOKEN } });
  fireEvent.click(screen.getByRole("button", { name: "Add" }));

  expect(await screen.findByText("9c1d")).toBeInTheDocument();
  expect(api.add).toHaveBeenCalledWith("openai", TOKEN);
  expect(screen.queryByDisplayValue(TOKEN)).not.toBeInTheDocument();
});

it("replaces a token, and forgets the value typed when it is refused", async () => {
  api.replace.mockRejectedValueOnce(new APIError(503, "vault_unavailable"));
  api.replace.mockResolvedValueOnce({
    ...SLACK,
    last_four: "9c1d",
    rotated_at: "2026-12-31T10:00:00",
  });
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Replace the Slack token" }));
  const field = screen.getByLabelText("New token");
  fireEvent.change(field, { target: { value: TOKEN } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("cannot be stored right now");
  expect(field).toHaveValue("");

  fireEvent.change(field, { target: { value: TOKEN } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("9c1d")).toBeInTheDocument();
  expect(screen.getByText(/Replaced on/)).toBeInTheDocument();
});

it("asks before revoking and says to revoke at the provider too", async () => {
  api.revoke.mockResolvedValue(undefined);
  show("fr");

  fireEvent.click(await screen.findByRole("button", { name: "Révoquer le jeton Slack" }));
  expect(api.revoke).not.toHaveBeenCalled();
  expect(screen.getByText(/aussi le révoquer chez Slack/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Révoquer et effacer" }));

  await waitFor(() => expect(screen.queryByText("4f2a")).not.toBeInTheDocument());
  expect(api.revoke).toHaveBeenCalledWith("1");
});

it("only lets a free account revoke", async () => {
  api.list.mockResolvedValue({ ...LIST, can_write: false });
  show();

  expect(await screen.findByRole("button", { name: "Revoke the Slack token" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Replace the Slack token" })).toBeNull();
  expect(screen.queryByLabelText("Token")).toBeNull();
  expect(screen.getByRole("link", { name: "View plans" })).toBeInTheDocument();
});

it.each([
  ["nothing is open", () => api.list.mockResolvedValue({ ...LIST, services: [], tokens: [] })],
  ["the member may not manage it", () => api.list.mockRejectedValue(new APIError(403, "no"))],
])("shows nothing when %s", async (_case, answer) => {
  answer();
  const { container } = show();

  await waitFor(() => expect(api.list).toHaveBeenCalled());
  await waitFor(() => expect(container).toBeEmptyDOMElement());
});

it("offers to try again after a failure", async () => {
  api.list.mockRejectedValueOnce(new Error("down"));
  show();

  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  expect(await screen.findByText("4f2a")).toBeInTheDocument();
});
