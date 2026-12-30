"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { RefreshCw } from "lucide-react";
import { ActionsSummary } from "@/components/findings/ActionsSummary";
import { FindingCard } from "@/components/findings/FindingCard";
import { LinkedFinding } from "@/components/findings/LinkedFinding";
import { SavingsByType } from "@/components/findings/SavingsByType";
import { ScoreHistory } from "@/components/findings/ScoreHistory";
import { demoAPI, findingsAPI } from "@/lib/api";
import { STATUS_VIEWS, type StatusView } from "@/lib/findings";
import { useAccountStore } from "@/stores/useAccountStore";
import { useScanStore } from "@/stores/useScanStore";
import type { ActionPage, PriorityAction } from "@/types/actions";
import type { Finding, FindingPage } from "@/types/findings";

const PAGE_SIZE = 25;
const SCAN_REFRESH_MS = 5000;

function isActionPage(page: ActionPage | FindingPage): page is ActionPage {
  return "health_score" in page;
}

function cards(page: ActionPage | FindingPage): { finding: Finding; action?: PriorityAction }[] {
  return isActionPage(page)
    ? page.items.map((action) => ({ finding: action.finding, action }))
    : page.items.map((finding) => ({ finding }));
}

/**
 * Priority actions (V0-12): one ranked list of what to do, cost and risk
 * together, with the health score. The other tabs list the findings ignored
 * by the user or resolved by a scan. Free plans see a redacted preview.
 *
 * `demo` is the public page (V0-19): made-up data, no account, read only.
 */
export function PriorityActions({ demo = false }: { demo?: boolean }) {
  const t = useTranslations("findings");
  const tActions = useTranslations("priorityActions");
  const tDemo = useTranslations("demo");
  const [view, setView] = useState<StatusView>("active");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<ActionPage | FindingPage | null>(null);
  // Kept while another tab is open: the score does not depend on the tab.
  const [summary, setSummary] = useState<ActionPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  const { accounts, fetchAccounts } = useAccountStore();
  const [accountId, setAccountId] = useState("");
  const severalAccounts = !demo && accounts.length > 1;

  const { scans, fetchScans } = useScanStore();
  // The store may hold the scans of a signed-in visitor: not those of the demo.
  const scanning =
    !demo && scans.some((s) => s.status === "pending" || s.status === "in_progress");

  // Only the latest request may write: a slow answer for the previous tab is dropped.
  const lastRequest = useRef(0);

  const load = useCallback(async () => {
    const request = ++lastRequest.current;
    setLoading(true);
    setFailed(false);
    try {
      const api = demo ? demoAPI : findingsAPI;
      const account = accountId || undefined;
      const actions =
        view !== "active"
          ? null
          : demo
            ? await demoAPI.listPriorityActions(PAGE_SIZE, offset)
            : await findingsAPI.listPriorityActions(PAGE_SIZE, offset, account);
      const result =
        actions ??
        (await api.listFindings({
          status: [...STATUS_VIEWS[view]],
          ...(account && { cloud_account_id: account }),
          limit: PAGE_SIZE,
          offset,
        }));
      if (request !== lastRequest.current) return;
      if (actions) setSummary(actions);
      if (result.items.length === 0 && offset > 0) {
        // The last finding of this page was just handled: step back one page.
        setOffset(Math.max(0, offset - PAGE_SIZE));
        return;
      }
      setPage(result);
    } catch {
      if (request === lastRequest.current) setFailed(true);
    } finally {
      if (request === lastRequest.current) setLoading(false);
    }
  }, [demo, view, offset, accountId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (demo) return;
    void fetchScans();
    void fetchAccounts();
  }, [demo, fetchScans, fetchAccounts]);

  // A running scan stores findings as it goes: show them without waiting for
  // its end, then reload once more for the last ones and the new score.
  const wasScanning = useRef(false);
  useEffect(() => {
    if (!scanning) {
      if (wasScanning.current) void load();
      wasScanning.current = false;
      return;
    }
    wasScanning.current = true;
    const interval = setInterval(() => {
      void fetchScans();
      void load();
    }, SCAN_REFRESH_MS);
    return () => clearInterval(interval);
  }, [scanning, fetchScans, load]);

  return (
    <div className="space-y-4 md:space-y-6">
      <div>
        <h1 className="text-2xl md:text-3xl font-bold text-gray-900">{tActions("title")}</h1>
        <p className="mt-1 md:mt-2 text-sm md:text-base text-gray-600">{tActions("subtitle")}</p>
      </div>

      {!demo && <LinkedFinding onChanged={() => void load()} />}

      {scanning && (
        <p
          role="status"
          className="flex items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900"
        >
          <RefreshCw className="h-4 w-4 animate-spin" />
          {tActions("scanning")}
        </p>
      )}

      {/* The free preview covers the whole organization: no filter there. */}
      {severalAccounts && page && !page.redacted && (
        <label className="flex flex-wrap items-center gap-2 text-sm font-medium text-gray-700">
          {tActions("account.label")}
          <select
            value={accountId}
            onChange={(event) => {
              setAccountId(event.target.value);
              setOffset(0);
              setView("active"); // the totals above follow the actions tab
            }}
            className="rounded-lg border border-gray-300 bg-white px-3 py-1.5 font-normal"
          >
            <option value="">{tActions("account.all")}</option>
            {accounts.map((account) => (
              <option key={account.id} value={account.id}>
                {account.account_name}
              </option>
            ))}
          </select>
          {accountId && (
            <span className="font-normal text-gray-600">{tActions("account.scoreNote")}</span>
          )}
        </label>
      )}

      {summary && <ActionsSummary page={summary} />}
      {!demo && summary?.health_score && (
        <ScoreHistory
          refreshKey={`${summary.health_score.date}:${summary.health_score.score}:${summary.redacted}`}
        />
      )}
      {summary && <SavingsByType page={summary} />}

      <div className="flex flex-wrap items-center justify-between gap-3">
        {!page?.redacted && (
          <div className="inline-flex rounded-lg border bg-white p-1" role="tablist">
            {(Object.keys(STATUS_VIEWS) as StatusView[]).map((key) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={view === key}
                onClick={() => {
                  setView(key);
                  setOffset(0);
                }}
                className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                  view === key ? "bg-gray-900 text-white" : "text-gray-600 hover:bg-gray-50"
                }`}
              >
                {t(`views.${key}`)}
              </button>
            ))}
          </div>
        )}
        {page && (
          <p className="text-sm text-gray-600">
            {isActionPage(page)
              ? tActions("total", { count: page.total })
              : t("total", { count: page.total })}
          </p>
        )}
      </div>

      {page?.redacted && (
        <div className="flex flex-col gap-2 rounded-lg border border-blue-200 bg-blue-50 p-4 text-sm text-blue-900 sm:flex-row sm:items-center sm:justify-between">
          <p>
            {summary && summary.hidden > 0
              ? tActions("hidden", { count: summary.hidden })
              : tActions("previewNotice")}
          </p>
          <Link href="/pricing" className="font-semibold underline whitespace-nowrap">
            {t("upgrade")}
          </Link>
        </div>
      )}

      {loading && !page ? (
        <div className="flex justify-center py-12">
          <RefreshCw className="h-8 w-8 animate-spin text-gray-400" />
        </div>
      ) : failed ? (
        <div className="rounded-lg border border-red-200 bg-red-50 p-6 text-center text-sm text-red-800">
          <p>{demo ? tDemo("unavailable") : t("loadError")}</p>
          <button
            type="button"
            onClick={() => void load()}
            className="mt-2 font-semibold underline"
          >
            {t("retry")}
          </button>
        </div>
      ) : page && page.items.length === 0 ? (
        <div className="rounded-lg border border-dashed border-gray-300 p-12 text-center text-gray-600">
          {isActionPage(page) ? tActions(scanning ? "emptyScanning" : "empty") : t("empty")}
        </div>
      ) : (
        <div className="space-y-4">
          {page &&
            cards(page).map(({ finding, action }) => (
              <FindingCard
                // Remount when the server value changes, so local inputs follow.
                key={`${finding.id}:${finding.redacted ? "" : finding.owner}:${finding.environment}:${finding.status}`}
                finding={finding}
                action={action}
                accountName={
                  severalAccounts
                    ? accounts.find((a) => a.id === finding.cloud_account_id)?.account_name
                    : undefined
                }
                readOnly={demo}
                onStatusChanged={() => void load()}
                onResourceCorrected={() => void load()}
              />
            ))}
        </div>
      )}

      {page && !page.redacted && page.total > PAGE_SIZE && (
        <div className="flex justify-between">
          <button
            type="button"
            disabled={offset === 0 || loading}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            className="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 disabled:opacity-50"
          >
            {t("previous")}
          </button>
          <button
            type="button"
            disabled={offset + PAGE_SIZE >= page.total || loading}
            onClick={() => setOffset(offset + PAGE_SIZE)}
            className="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 disabled:opacity-50"
          >
            {t("next")}
          </button>
        </div>
      )}
    </div>
  );
}
