import { render, screen, within } from "@testing-library/react";
import en from "../../messages/en.json";
import fr from "../../messages/fr.json";
import { AWS_POLICY_ACTIONS } from "@/lib/awsPolicy";
import SecurityPage from "@/app/security/page";

jest.mock("next-intl/server", () => ({
  getTranslations: async (namespace: string) => (key: string) =>
    `${namespace}.${key}`
      .split(".")
      .reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], en),
}));
jest.mock("@/components/landing", () => ({ LandingNav: () => null }));
jest.mock("@/components/layout/Footer", () => ({ Footer: () => null }));

describe("/security page", () => {
  it("lists every action of the AWS policy, and nothing else", async () => {
    render(await SecurityPage());
    const items = within(screen.getByTestId("aws-permissions"))
      .getAllByRole("listitem")
      .map((li) => li.textContent);
    expect(items).toEqual([...AWS_POLICY_ACTIONS]);
  });

  it("says keys are stored today, not that nothing is stored", async () => {
    render(await SecurityPage());
    expect(screen.getByText(en.security.access.keys)).toBeTruthy();
    // Rule 7.2: until role-based access ships, never claim keys are not stored.
    for (const locale of [en.security, fr.security]) {
      expect(Object.values(locale.notStored).join(" ")).not.toMatch(/key|clé|credential|secret/i);
    }
  });
});
