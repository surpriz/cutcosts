import "@testing-library/jest-dom";
import { render, renderHook, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../messages/en.json";
import { Sidebar } from "@/components/layout/Sidebar";
import { preferencesAPI } from "@/lib/api";
import { useOnboardingRedirect } from "../useOnboardingRedirect";

const push = jest.fn();
jest.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  usePathname: () => "/dashboard/findings",
}));
jest.mock("@/lib/api", () => ({ preferencesAPI: { getOnboardingStatus: jest.fn() } }));
jest.mock("@/stores/useAuthStore", () => ({
  useAuthStore: (pick: (state: object) => unknown) => pick({ user: null, logout: jest.fn() }),
}));
jest.mock("@/stores/useOnboardingStore", () => ({
  useOnboardingStore: () => ({ isCompleted: true, dismissed: false, completeOnboarding: jest.fn() }),
}));

const status = preferencesAPI.getOnboardingStatus as jest.Mock;

beforeEach(() => {
  push.mockClear();
  jest.spyOn(console, "log").mockImplementation(() => {});
  jest.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => jest.restoreAllMocks());

it.each([
  ["onboarding done", () => status.mockResolvedValue({ should_show_onboarding: false }), "/dashboard/findings"],
  ["new user", () => status.mockResolvedValue({ should_show_onboarding: true }), "/onboarding"],
  ["API down, onboarding done", () => status.mockRejectedValue(new Error("down")), "/dashboard/findings"],
])("sign-in with %s", async (_, arrange, expected) => {
  arrange();
  const { result } = renderHook(() => useOnboardingRedirect());
  await result.current.redirectIfNeeded();
  expect(push.mock.calls).toEqual([[expected]]);
});

it("lists the priority actions first in the menu", () => {
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      <Sidebar />
    </NextIntlClientProvider>
  );
  const [first, second] = screen.getAllByRole("link");
  expect(first).toHaveTextContent(en.priorityActions.nav);
  expect(second).toHaveAttribute("href", "/dashboard");
});
