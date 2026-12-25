import "@testing-library/jest-dom";
import { render, screen } from "@testing-library/react";
import { readFileSync } from "fs";
import { join } from "path";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import fr from "../../../../messages/fr.json";
import { useAuthStore } from "@/stores/useAuthStore";
import type { User } from "@/types";
import { DemoBanner } from "../DemoBanner";

const fetchCurrentUser = jest.fn();

function show(user: Partial<User> | null, locale = "en", messages: typeof en = en) {
  useAuthStore.setState({ user: user as User | null, fetchCurrentUser });
  return render(
    <NextIntlClientProvider locale={locale} messages={messages}>
      <DemoBanner />
    </NextIntlClientProvider>
  );
}

describe("DemoBanner", () => {
  beforeEach(() => fetchCurrentUser.mockClear());

  it.each([
    ["en", en, "Demonstration data"],
    ["fr", fr, "Données de démonstration"],
  ])("names demo data and cannot be dismissed (%s)", (locale, messages, title) => {
    show({ is_demo: true }, locale, messages);
    expect(screen.getByRole("status")).toHaveTextContent(title);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("stays hidden for a real organization", () => {
    const { container } = show({ is_demo: false });
    expect(container).toBeEmptyDOMElement();
    expect(fetchCurrentUser).not.toHaveBeenCalled();
  });

  it("loads the user on screens that do not", () => {
    show(null);
    expect(fetchCurrentUser).toHaveBeenCalledTimes(1);
  });

  it.each([
    "app/dashboard/layout.tsx",
    "app/(dashboard)/dashboard/layout.tsx",
    "app/onboarding/page.tsx",
  ])("is part of %s", (file) => {
    const source = readFileSync(join(process.cwd(), "src", file), "utf8");
    expect(source).toContain("<DemoBanner />");
  });
});
