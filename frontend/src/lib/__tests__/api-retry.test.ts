/** @jest-environment jsdom */
import { findingsAPI, scansAPI } from "../api";
import { useLoadFailureStore } from "@/stores/useLoadFailureStore";
import useSubscriptionStore from "@/stores/useSubscriptionStore";

jest.mock("@sentry/nextjs", () => ({ captureException: jest.fn() }));

const answer = (status: number, body: unknown = {}) =>
  ({ ok: status < 400, status, json: async () => body }) as Response;
const fetchMock = jest.fn();

beforeEach(() => {
  fetchMock.mockReset();
  global.fetch = fetchMock;
  jest.spyOn(global, "setTimeout").mockImplementation(((run: () => void) => {
    run();
    return 0;
  }) as never);
  useLoadFailureStore.getState().clear();
});
afterEach(() => jest.restoreAllMocks());

const failed = () => useLoadFailureStore.getState().failed;

it("waits and tries again when there are too many requests", async () => {
  fetchMock.mockResolvedValueOnce(answer(429)).mockResolvedValueOnce(answer(200, { total: 3 }));
  await expect(findingsAPI.listPriorityActions(1, 0)).resolves.toEqual({ total: 3 });
  expect(failed()).toBe(false);
});

it("says so when it still fails, instead of looking empty", async () => {
  fetchMock.mockResolvedValue(answer(429));
  await expect(findingsAPI.listPriorityActions(1, 0)).rejects.toThrow();
  expect(fetchMock).toHaveBeenCalledTimes(3);
  expect(failed()).toBe(true);
});

it("never replays a write", async () => {
  fetchMock.mockResolvedValue(answer(429));
  await expect(scansAPI.create({ cloud_account_id: "a" } as never)).rejects.toThrow();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(failed()).toBe(false);
});

it("does not turn a paying customer into a free one", async () => {
  const paid = { plan: { name: "starter", has_finding_details: true } };
  useSubscriptionStore.setState({ currentSubscription: paid as never });
  fetchMock.mockResolvedValue(answer(500));
  await useSubscriptionStore.getState().fetchCurrentSubscription();
  expect(useSubscriptionStore.getState().currentSubscription).toBe(paid);

  useSubscriptionStore.setState({ currentSubscription: null });
  await useSubscriptionStore.getState().fetchCurrentSubscription();
  expect(useSubscriptionStore.getState().currentSubscription).toBeNull();
});
