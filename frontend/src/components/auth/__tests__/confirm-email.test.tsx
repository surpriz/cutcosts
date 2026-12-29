import "@testing-library/jest-dom";
import { fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import { authAPI } from "@/lib/api";
import { ConfirmEmailChange } from "../ConfirmEmailChange";

jest.mock("@/lib/api", () => ({
  APIError: class extends Error {},
  authAPI: { confirmEmailChange: jest.fn() },
}));

it("changes the address on click, never on opening", async () => {
  const confirm = authAPI.confirmEmailChange as jest.Mock;
  confirm.mockResolvedValue(undefined);
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      <ConfirmEmailChange token="t" />
    </NextIntlClientProvider>
  );
  expect(confirm).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Use this address" }));

  expect(await screen.findByRole("status")).toHaveTextContent("Done");
  expect(confirm).toHaveBeenCalledWith("t");
});
