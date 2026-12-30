import "@testing-library/jest-dom";
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import { APIError, findingsAPI } from "@/lib/api";
import { rememberPage, takeRememberedPage } from "@/lib/returnTo";
import { LinkedFinding } from "../LinkedFinding";

jest.mock("@/lib/api", () => ({
  APIError: class extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
  findingsAPI: { getFinding: jest.fn() },
}));
jest.mock("../FindingCard", () => ({
  FindingCard: ({ finding, showFix }: { finding: { id: string }; showFix: boolean }) => (
    <p>{`card ${finding.id} ${showFix}`}</p>
  ),
}));

const get = findingsAPI.getFinding as jest.Mock;
const show = (address: string) => {
  window.history.replaceState({}, "", address);
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <LinkedFinding onChanged={jest.fn()} />
    </NextIntlClientProvider>
  );
};

beforeEach(() => jest.resetAllMocks());

it("opens the finding of the link, with its correction", async () => {
  get.mockResolvedValue({ id: "f1" });
  show("/dashboard/findings?finding=f1");
  expect(await screen.findByText("card f1 true")).toBeInTheDocument();
});

it.each([
  [404, en.findings.linked.missing],
  [402, en.findings.linked.paid],
  [500, en.findings.linked.failed],
])("explains a %s", async (status, text) => {
  get.mockRejectedValue(new APIError(status, "x"));
  show("/dashboard/findings?finding=f1");
  expect(await screen.findByRole("alert")).toHaveTextContent(text);
});

it("shows nothing without a link", () => {
  const { container } = show("/dashboard/findings");
  expect(container).toBeEmptyDOMElement();
  expect(get).not.toHaveBeenCalled();
});

it("comes back to the linked page after signing in, once, and only inside the application", () => {
  window.history.replaceState({}, "", "/dashboard/findings?finding=f1");
  rememberPage();
  expect(takeRememberedPage()).toBe("/dashboard/findings?finding=f1");
  expect(takeRememberedPage()).toBeNull();
  sessionStorage.setItem("return_to", "//evil.example");
  expect(takeRememberedPage()).toBeNull();
});
