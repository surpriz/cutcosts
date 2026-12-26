import "@testing-library/jest-dom";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { OnboardingBanner } from "../OnboardingBanner";
import { useOnboardingStore } from "@/stores/useOnboardingStore";
import { useScanStore } from "@/stores/useScanStore";
import { preferencesAPI, scansAPI } from "@/lib/api";

jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn() }) }));
jest.mock("@/lib/api", () => ({
  scansAPI: { list: jest.fn() },
  preferencesAPI: { dismissOnboarding: jest.fn() },
}));

const list = scansAPI.list as jest.Mock;
const banner = () => screen.queryByText(/Complete Your Setup/);

beforeEach(() => {
  jest.clearAllMocks();
  useOnboardingStore.getState().resetOnboarding();
  useScanStore.setState({ scans: [], error: null });
});

const open = () => act(async () => void render(<OnboardingBanner />));

it("guides a user who never ran a scan", async () => {
  list.mockResolvedValue([]);
  await open();
  expect(banner()).toBeInTheDocument();
  expect(list).toHaveBeenCalledTimes(1);
});

it("stays away on a screen that does not load the scans itself", async () => {
  list.mockResolvedValue([{ status: "completed" }]);
  await open();
  expect(banner()).not.toBeInTheDocument();

  // The dashboard may reset the setup state: still no banner.
  await act(async () => useOnboardingStore.getState().resetOnboarding());
  expect(banner()).not.toBeInTheDocument();
});

it("claims nothing when the scans cannot be read", async () => {
  list.mockRejectedValue(new Error("429"));
  await open();
  expect(banner()).not.toBeInTheDocument();
});

it("tells the server when it is dismissed, else it would come back", async () => {
  list.mockResolvedValue([]);
  await open();
  await act(async () => void fireEvent.click(screen.getByLabelText("Dismiss")));
  expect(banner()).not.toBeInTheDocument();
  expect(preferencesAPI.dismissOnboarding).toHaveBeenCalled();
});

it("remembers the setup after a reload", async () => {
  useOnboardingStore.getState().setFirstScanCompleted(true);
  await useOnboardingStore.persist.rehydrate();
  expect(useOnboardingStore.getState().firstScanCompleted).toBe(true);
  expect(JSON.parse(localStorage.getItem("cloudwaste-onboarding")!).state.firstScanCompleted).toBe(
    true
  );
});
