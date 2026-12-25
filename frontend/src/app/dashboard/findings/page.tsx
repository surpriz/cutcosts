"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { RefreshCw } from "lucide-react";
import { ActionsSummary } from "@/components/findings/ActionsSummary";
import { FindingCard } from "@/components/findings/FindingCard";
import { SavingsByType } from "@/components/findings/SavingsByType";
import { findingsAPI } from "@/lib/api";
import { STATUS_VIEWS, type StatusView } from "@/lib/findings";
import type { ActionPage, PriorityAction } from "@/types/actions";
import type { Finding, FindingPage } from "@/types/findings";

const PAGE_SIZE = 25;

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
 */
export default function FindingsPage() {
  const t = useTranslations("findings");
  const tActions = useTranslations("priorityActions");
  const [view, setView] = useState<StatusView>("active");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<ActionPage | FindingPage | null>(null);
  // Kept while another tab is open: the score does not depend on the tab.
  const [summary, setSummary] = useState<ActionPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  // Only the latest request may write: a slow answer for the previous tab is dropped.
  const lastRequest = useRef(0);

  const load = useCallback(async () => {
    const request = ++lastRequest.current;
    setLoading(true);
    setFailed(false);
    try {
      const actions =
        view === "active" ? await findingsAPI.listPriorityActions(PAGE_SIZE, offset) : null;
      const result =
        actions ??
        (await findingsAPI.listFindings({
          status: [...STATUS_VIEWS[view]],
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
  }, [view, offset]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-4 md:space-y-6">
      <div>
        <h1 className="text-2xl md:text-3xl font-bold text-gray-900">{tActions("title")}</h1>
        <p className="mt-1 md:mt-2 text-sm md:text-base text-gray-600">{tActions("subtitle")}</p>
      </div>

      {summary && <ActionsSummary page={summary} />}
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
          <p>{t("loadError")}</p>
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
          {isActionPage(page) ? tActions("empty") : t("empty")}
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
