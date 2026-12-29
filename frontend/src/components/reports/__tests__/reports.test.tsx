import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import { reportsAPI } from "@/lib/api";
import { attachmentName, formatPeriod, nextPeriod } from "@/lib/reports";
import type { Report, ReportList } from "@/types/reports";
import { Reports } from "../Reports";
import { Unsubscribe } from "../Unsubscribe";

jest.mock("@/lib/api", () => ({
  reportsAPI: {
    list: jest.fn(),
    create: jest.fn(),
    changeSettings: jest.fn(),
    download: jest.fn(),
    unsubscribe: jest.fn(),
  },
}));
const api = reportsAPI as jest.Mocked<typeof reportsAPI>;

const report = (extra: Partial<Report> = {}): Report => ({
  id: "r1",
  period: "2026-12",
  locale: "en",
  status: "ready",
  requested_at: "2027-01-01T07:00:00",
  ...extra,
});
const list = (extra: Partial<ReportList> = {}): ReportList => ({
  redacted: false,
  items: [report()],
  settings: { locale: "en", can_change_locale: true, monthly_email: true },
  next_period: "2026-12",
  can_generate: true,
  ...extra,
});
const show = (element: ReactElement, locale: "en" | "fr" = "en") =>
  render(
    <NextIntlClientProvider locale={locale} messages={locale === "fr" ? fr : en}>
      {element}
    </NextIntlClientProvider>,
  );

beforeEach(() => jest.resetAllMocks());

it("reads the month and the file name", () => {
  expect(formatPeriod("2026-12", "fr")).toBe("décembre 2026");
  expect([nextPeriod("2026-12"), nextPeriod("2026-01")]).toEqual(["2027-01", "2026-02"]);
  expect(attachmentName('attachment; filename="a.pdf"', "b.pdf")).toBe("a.pdf");
  expect(attachmentName(null, "b.pdf")).toBe("b.pdf");
});

it("downloads a ready report and does not offer to create it again", async () => {
  api.list.mockResolvedValue(list());
  show(<Reports />, "fr");
  fireEvent.click(
    await screen.findByRole("button", { name: "Télécharger le rapport de décembre 2026" }),
  );
  await waitFor(() => expect(api.download).toHaveBeenCalledWith(report()));
  expect(screen.queryByRole("button", { name: fr.reports.generate })).not.toBeInTheDocument();
});

it("creates the missing report in the chosen language, then says it is on its way", async () => {
  api.list.mockResolvedValueOnce(list({ items: [report({ locale: "fr" })] }));
  api.list.mockResolvedValue(list({ items: [report({ status: "pending" })] }));
  show(<Reports />);
  fireEvent.click(await screen.findByRole("button", { name: en.reports.generate }));
  expect(await screen.findByText(en.reports.pending)).toBeInTheDocument();
  expect(api.create).toHaveBeenCalledWith("en");
});

it.each([
  ["fr", "Votre premier rapport sera disponible le 1er janvier 2027, si un scan se termine d'ici là."],
  ["en", "Your first report will be available on 1 January 2027, if a scan finishes by then."],
] as const)("says when the first report comes out (%s)", async (locale, text) => {
  // In December: November has no scan, December is still running.
  api.list.mockResolvedValue(list({ items: [], next_period: "2026-11", can_generate: false }));
  show(<Reports />, locale);
  expect(await screen.findByText(text)).toBeInTheDocument();
});

it("changes the language and the email", async () => {
  api.list.mockResolvedValue(list());
  show(<Reports />);
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "fr" } });
  await waitFor(() => expect(api.changeSettings).toHaveBeenCalledWith({ locale: "fr" }));
  await waitFor(() => expect(screen.getByRole("checkbox")).toBeEnabled());
  fireEvent.click(screen.getByRole("checkbox"));
  await waitFor(() => expect(api.changeSettings).toHaveBeenCalledWith({ monthly_email: false }));
});

it("shows no email choice to a member who is not an owner", async () => {
  api.list.mockResolvedValue(
    list({ settings: { locale: "en", can_change_locale: false, monthly_email: null } }),
  );
  show(<Reports />);
  expect(await screen.findByRole("combobox")).toBeDisabled();
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
});

it("invites a free account to a paid plan", async () => {
  api.list.mockResolvedValue(
    list({ redacted: true, items: [], settings: null, next_period: null, can_generate: false }),
  );
  show(<Reports />);
  expect(await screen.findByRole("link", { name: "See plans" })).toHaveAttribute(
    "href",
    "/pricing",
  );
  expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
});

it("says when something failed", async () => {
  api.list.mockResolvedValue(list());
  api.download.mockRejectedValue(new Error("down"));
  show(<Reports />);
  fireEvent.click(await screen.findByRole("button", { name: /^Download/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent(en.reports.actionError);
});

it.each([
  [true, en.reports.unsubscribe.done.title],
  [false, en.reports.unsubscribe.failed.title],
])("unsubscribes as soon as the page opens (%s)", async (works, title) => {
  if (works) api.unsubscribe.mockResolvedValue(undefined);
  else api.unsubscribe.mockRejectedValue(new Error("bad link"));
  show(<Unsubscribe token="T" />);
  expect(await screen.findByRole("heading", { name: title })).toBeInTheDocument();
  expect(api.unsubscribe).toHaveBeenCalledTimes(1);
  expect(api.unsubscribe).toHaveBeenCalledWith("T");
});
