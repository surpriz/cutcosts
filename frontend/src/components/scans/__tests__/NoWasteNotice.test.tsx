import "@testing-library/jest-dom";
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import { NoWasteNotice } from "../NoWasteNotice";

describe("NoWasteNotice", () => {
  it.each([
    ["en", en],
    ["fr", fr],
  ])("points to the flaws and never says the account is clean (%s)", (locale, messages) => {
    const { container } = render(
      <NextIntlClientProvider locale={locale} messages={messages}>
        <NoWasteNotice />
      </NextIntlClientProvider>
    );

    expect(screen.getByRole("link", { name: messages.noWaste.link })).toHaveAttribute(
      "href",
      "/dashboard/findings"
    );
    expect(container).not.toHaveTextContent(/clean|optimi[sz]ed|propre|optimisé/i);
  });
});
