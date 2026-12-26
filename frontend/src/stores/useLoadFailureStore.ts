import { create } from "zustand";

/** Set when some data on screen could not be loaded: what is shown is incomplete. */
export const useLoadFailureStore = create<{ failed: boolean; report: () => void; clear: () => void }>(
  (set) => ({
    failed: false,
    report: () => set({ failed: true }),
    clear: () => set({ failed: false }),
  })
);
