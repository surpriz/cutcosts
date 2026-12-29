"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { AlertCircle, ArrowRight, Check, Loader2, Search } from "lucide-react";
import { INTERRUPTED } from "@/components/scans/ScanIssueNotice";
import { scansAPI } from "@/lib/api";
import { connectsWithoutKeys } from "@/lib/providers";
import { useAccountStore } from "@/stores/useAccountStore";
import { useScanStore } from "@/stores/useScanStore";
import type { ScanProgress } from "@/types";

interface RunScanStepProps {
  onNext: () => void;
  onBack: () => void;
}

const POLL_MS = 3000;

/**
 * Third onboarding step: starts a real scan and follows it. Everything shown
 * comes from the API; no simulated progress and no promised duration.
 */
export function RunScanStep({ onNext, onBack }: RunScanStepProps) {
  const t = useTranslations("onboarding.runScan");
  const tIssue = useTranslations("scanIssue");
  const { accounts, fetchAccounts } = useAccountStore();
  const { scans, fetchScans, fetchSummary, createScan } = useScanStore();
  const [progress, setProgress] = useState<ScanProgress | null>(null);
  const [isStarting, setIsStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchAccounts();
    fetchScans();
  }, [fetchAccounts, fetchScans]);

  // An account whose role is not verified yet cannot be scanned.
  const account = accounts.find(
    (a) => !connectsWithoutKeys(a) || a.connection_status === "connected"
  );
  const activeScanId = scans.find(
    (s) => s.status === "pending" || s.status === "in_progress"
  )?.id;
  const isCompleted = !activeScanId && scans.some((s) => s.status === "completed");
  const lastFailed = !activeScanId && !isCompleted && scans[0]?.status === "failed";

  useEffect(() => {
    if (!activeScanId) return;
    let cancelled = false;

    const poll = async () => {
      try {
        const next = await scansAPI.getProgress(activeScanId);
        if (cancelled) return;
        setProgress(next);
        if (next.state === "SUCCESS" || next.state === "FAILURE") {
          await Promise.all([fetchScans(), fetchSummary()]);
        }
      } catch {
        // One missed poll is harmless: the next one tells.
      }
    };

    poll();
    const interval = setInterval(poll, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [activeScanId, fetchScans, fetchSummary]);

  const handleStart = async () => {
    if (!account) return;
    setIsStarting(true);
    setError(null);
    setProgress(null);
    try {
      await createScan({ cloud_account_id: account.id, scan_type: "manual" });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setIsStarting(false);
    }
  };

  const state = activeScanId ? "running" : isCompleted ? "completed" : "ready";
  const percent = progress?.percent ?? 0;

  return (
    <div className="mx-auto max-w-4xl text-center">
      <div className="mb-8">
        <div className="mb-4 inline-flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-purple-600 to-pink-600 shadow-lg">
          {state === "running" ? (
            <Loader2 className="h-8 w-8 animate-spin text-white" />
          ) : state === "completed" ? (
            <Check className="h-8 w-8 text-white" />
          ) : (
            <Search className="h-8 w-8 text-white" />
          )}
        </div>
        <h2 className="mb-3 text-3xl font-extrabold text-gray-900 md:text-4xl">
          {t(`${state}.title`)}
        </h2>
        <p className="text-lg text-gray-600">{t(`${state}.body`)}</p>
      </div>

      {(error || lastFailed) && (
        <div
          role="alert"
          className="mb-6 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700"
        >
          {t("failed")}{" "}
          {error ??
            (INTERRUPTED.test(scans[0]?.error_message ?? "")
              ? tIssue("interrupted")
              : scans[0]?.error_message)}
        </div>
      )}

      {state === "running" && (
        <div className="mb-8 rounded-2xl border-2 border-purple-300 bg-purple-50 p-8">
          <div
            role="progressbar"
            aria-valuenow={percent}
            aria-valuemin={0}
            aria-valuemax={100}
            className="h-4 overflow-hidden rounded-full bg-gray-200"
          >
            <div
              className="h-full rounded-full bg-gradient-to-r from-purple-600 to-pink-600 transition-all duration-500"
              style={{ width: `${percent}%` }}
            />
          </div>
          <p className="mt-3 text-sm text-gray-600">
            {!progress || progress.state === "PENDING"
              ? t("running.waiting")
              : progress.region
              ? t("running.region", { percent, region: progress.region })
              : t("running.percent", { percent })}
          </p>
          {!!progress?.findings_found && (
            <Link
              href="/dashboard/findings"
              className="mt-4 inline-flex items-center gap-2 font-semibold text-purple-700 underline"
            >
              {t("running.found", { count: progress.findings_found })}
              <ArrowRight className="h-4 w-4" />
            </Link>
          )}
        </div>
      )}

      {state === "completed" && (
        <div className="mb-8 flex flex-col justify-center gap-4 sm:flex-row">
          <Link
            href="/dashboard/findings"
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-green-600 px-8 py-4 text-lg font-semibold text-white shadow-lg hover:bg-green-700"
          >
            {t("completed.seeActions")}
            <ArrowRight className="h-5 w-5" />
          </Link>
          <button
            onClick={onNext}
            className="rounded-xl border-2 border-gray-300 bg-white px-6 py-3 font-semibold text-gray-700 hover:bg-gray-50"
          >
            {t("completed.next")}
          </button>
        </div>
      )}

      {state === "ready" && account && (
        <>
          <button
            onClick={handleStart}
            disabled={isStarting}
            className="mb-6 inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-purple-600 to-pink-600 px-8 py-4 text-lg font-semibold text-white shadow-lg disabled:opacity-50"
          >
            <Search className="h-5 w-5" />
            {t("ready.start", { account: account.account_name })}
          </button>
          <p className="text-sm text-gray-500">{t("ready.readOnly")}</p>
        </>
      )}

      {state === "ready" && !account && (
        <div className="mb-8 rounded-2xl border-2 border-orange-300 bg-orange-50 p-6">
          <h3 className="mb-3 flex items-center justify-center gap-3 text-xl font-bold text-orange-900">
            <AlertCircle className="h-6 w-6 text-orange-600" />
            {t("noAccount.title")}
          </h3>
          <p className="mb-4 text-orange-700">{t("noAccount.body")}</p>
          <button
            onClick={onBack}
            className="rounded-xl bg-orange-600 px-6 py-3 font-semibold text-white hover:bg-orange-700"
          >
            {t("noAccount.back")}
          </button>
        </div>
      )}
    </div>
  );
}
