"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { RefreshCw } from "lucide-react";
import { FindingCard } from "@/components/findings/FindingCard";
import { findingsAPI } from "@/lib/api";
import { STATUS_VIEWS, type StatusView } from "@/lib/findings";
import type { FindingPage } from "@/types/findings";

const PAGE_SIZE = 25;

/**
 * Findings list (V0-09, V0-10): status, environment and owner of each
 * finding, visible and editable. Free plans see redacted rows, read only.
 */
export default function FindingsPage() {
  const t = useTranslations("findings");
  const [view, setView] = useState<StatusView>("active");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<FindingPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  // Only the latest request may write: a slow answer for the previous tab is dropped.
  const lastRequest = useRef(0);

  const load = useCallback(async () => {
    const request = ++lastRequest.current;
    setLoading(true);
    setFailed(false);
    try {
      const result = await findingsAPI.listFindings({
        status: [...STATUS_VIEWS[view]],
        limit: PAGE_SIZE,
        offset,
      });
      if (request !== lastRequest.current) return;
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
        <h1 className="text-2xl md:text-3xl font-bold text-gray-900">{t("title")}</h1>
        <p className="mt-1 md:mt-2 text-sm md:text-base text-gray-600">{t("subtitle")}</p>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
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
        {page && <p className="text-sm text-gray-600">{t("total", { count: page.total })}</p>}
      </div>

      {page?.redacted && (
        <div className="flex flex-col gap-2 rounded-lg border border-blue-200 bg-blue-50 p-4 text-sm text-blue-900 sm:flex-row sm:items-center sm:justify-between">
          <p>{t("redactedNotice")}</p>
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
          <button type="button" onClick={() => void load()} className="mt-2 font-semibold underline">
            {t("retry")}
          </button>
        </div>
      ) : page && page.items.length === 0 ? (
        <div className="rounded-lg border border-dashed border-gray-300 p-12 text-center text-gray-600">
          {t("empty")}
        </div>
      ) : (
        <div className="space-y-4">
          {page?.items.map((finding) => (
            <FindingCard
              // Remount when the server value changes, so local inputs follow.
              key={`${finding.id}:${finding.owner}:${finding.environment}:${finding.status}`}
              finding={finding}
              onStatusChanged={() => void load()}
              onResourceCorrected={() => void load()}
            />
          ))}
        </div>
      )}

      {page && page.total > PAGE_SIZE && (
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
