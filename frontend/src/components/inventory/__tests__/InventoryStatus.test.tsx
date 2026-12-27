import "@testing-library/jest-dom";
import { act, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import fr from "../../../../messages/fr.json";
import { InventoryStatus, REFRESH_MS } from "../InventoryStatus";

const show = (pending: boolean, empty: boolean, onRefresh = jest.fn()) => {
  render(
    <NextIntlClientProvider locale="fr" messages={fr}>
      <InventoryStatus pending={pending} empty={empty} onRefresh={onRefresh} />
    </NextIntlClientProvider>
  );
  return onRefresh;
};

it("says the inventory is running and looks again by itself", () => {
  jest.useFakeTimers();
  const onRefresh = show(true, true);
  expect(screen.getByText(fr.inventory.pendingEmpty)).toBeInTheDocument();
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
  act(() => jest.advanceTimersByTime(REFRESH_MS));
  expect(onRefresh).toHaveBeenCalledTimes(1);
  jest.useRealTimers();
});

it("offers a scan only when nothing is running", () => {
  show(false, true);
  expect(screen.getByRole("link", { name: fr.inventory.scan })).toBeInTheDocument();
});

it("stays quiet when the inventory is complete", () => {
  show(false, false);
  expect(screen.queryByText(fr.inventory.emptyTitle)).not.toBeInTheDocument();
});
