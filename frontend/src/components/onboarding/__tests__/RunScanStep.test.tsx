import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import { scansAPI } from "@/lib/api";
import { useAccountStore } from "@/stores/useAccountStore";
import { useScanStore } from "@/stores/useScanStore";
import { RunScanStep } from "../RunScanStep";

const createScan = jest.fn().mockResolvedValue({});
const noop = jest.fn().mockResolvedValue(undefined);

function show(accounts: object[], scans: object[] = []) {
  useAccountStore.setState({ accounts, fetchAccounts: noop } as never);
  useScanStore.setState({ scans, createScan, fetchScans: noop, fetchSummary: noop } as never);
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <RunScanStep onNext={jest.fn()} onBack={jest.fn()} />
    </NextIntlClientProvider>
  );
}

const role = (connection_status: string) => ({
  id: "acc-1",
  account_name: "Production",
  connection_method: "role",
  connection_status,
});

describe("RunScanStep", () => {
  beforeEach(() => jest.clearAllMocks());

  it("starts a real scan of the connected account", async () => {
    show([role("connected")]);
    fireEvent.click(screen.getByRole("button", { name: "Scan Production" }));
    await waitFor(() =>
      expect(createScan).toHaveBeenCalledWith({ cloud_account_id: "acc-1", scan_type: "manual" })
    );
  });

  it("does not offer to scan an account whose role is not verified", () => {
    show([role("pending")]);
    expect(screen.getByText(en.onboarding.runScan.noAccount.title)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Scan / })).not.toBeInTheDocument();
  });

  it("shows the progress the API reports", async () => {
    jest.spyOn(scansAPI, "getProgress").mockResolvedValue({
      state: "PROGRESS",
      percent: 37,
      region: "eu-north-1",
    } as never);
    show([role("connected")], [{ id: "scan-1", status: "in_progress" }]);
    expect(await screen.findByText("37% · eu-north-1")).toBeInTheDocument();
    expect(scansAPI.getProgress).toHaveBeenCalledWith("scan-1");
  });
});
