"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { Download, RefreshCw } from "lucide-react";
import { reportsAPI } from "@/lib/api";
import { formatPeriod, nextPeriod } from "@/lib/reports";
import type { Report, ReportList, ReportLocale, ReportSettingsChange } from "@/types/reports";

const REFRESH_MS = 3000;
const LOCALES: readonly ReportLocale[] = ["en", "fr"];

/**
 * Monthly executive reports (V1-03): download them, ask for the one of last
 * month, choose its language and whether it comes by email.
 *
 * Free: an invitation, the API returns an empty list.
 */
export function Reports() {
  const t = useTranslations("reports");
  const tFindings = useTranslations("findings");
  const locale = useLocale();
  const [list, setList] = useState<ReportList | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [actionFailed, setActionFailed] = useState(false);
  const [busy, setBusy] = useState(false);

  // Only the latest request may write.
  const lastRequest = useRef(0);
  const load = useCallback(async () => {
    const request = ++lastRequest.current;
    try {
      const result = await reportsAPI.list();
      if (request !== lastRequest.current) return;
      setList(result);
      setLoadFailed(false);
    } catch {
      if (request === lastRequest.current) setLoadFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const building = list?.items.some((report) => report.status === "pending") ?? false;
  useEffect(() => {
    if (!building) return;
    const interval = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(interval);
  }, [building, load]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setActionFailed(false);
    try {
      await action();
      await load();
    } catch {
      setActionFailed(true);
    } finally {
      setBusy(false);
    }
  };
  const change = (settings: ReportSettingsChange) =>
    run(() => reportsAPI.changeSettings(settings));

  const settings = list?.settings;
  const missing =
    list?.can_generate &&
    settings &&
    !list.items.some(
      (r) =>
        r.period === list.next_period && r.locale === settings.locale && r.status !== "failed",
    );

  const status = (report: Report) => {
    if (report.status === "ready") {
      return (
        <button
          type="button"
          disabled={busy}
          onClick={() => void run(() => reportsAPI.download(report))}
          aria-label={t("downloadOf", { month: formatPeriod(report.period, locale) })}
          className="inline-flex items-center gap-2 rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-900 hover:bg-gray-50 disabled:opacity-50"
        >
          <Download className="h-4 w-4" aria-hidden="true" />
          {t("download")}
        </button>
      );
    }
    return (
      <span className="text-sm text-gray-600">
        {t(report.status === "pending" ? "pending" : "failed")}
      </span>
    );
  };

  return (
    <div className="space-y-4 md:space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900 md:text-3xl">{t("title")}</h1>
        <p className="mt-1 text-sm text-gray-600 md:mt-2 md:text-base">{t("subtitle")}</p>
      </div>

      {loadFailed && (
        <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          {t("loadError")}{" "}
          <button type="button" onClick={() => void load()} className="font-semibold underline">
            {tFindings("retry")}
          </button>
        </p>
      )}
      {actionFailed && (
        <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          {t("actionError")}
        </p>
      )}
      {!list && !loadFailed && (
        <div className="flex justify-center py-12">
          <RefreshCw className="h-8 w-8 animate-spin text-gray-400" aria-hidden="true" />
        </div>
      )}

      {list?.redacted && (
        <p className="rounded-lg border border-blue-200 bg-blue-50 p-4 text-sm text-blue-900">
          {t("paidOnly")}{" "}
          <Link href="/pricing" className="font-semibold underline">
            {tFindings("upgrade")}
          </Link>
        </p>
      )}

      {list && settings && (
        <>
          <section className="rounded-lg border bg-white">
            {missing && list.next_period && (
              <div className="flex flex-wrap items-center justify-between gap-3 p-4">
                <p className="text-sm text-gray-700">
                  {t("available", { month: formatPeriod(list.next_period, locale) })}
                </p>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void run(() => reportsAPI.create(settings.locale))}
                  className="rounded-lg bg-gray-900 px-4 py-2 text-sm font-semibold text-white hover:bg-gray-800 disabled:opacity-50"
                >
                  {t("generate")}
                </button>
              </div>
            )}
            {/* This month's report comes out on the 1st of the next one. */}
            {list.items.length === 0 && !missing && list.next_period && (
              <p className="p-6 text-sm text-gray-600">
                {t("empty", {
                  month: formatPeriod(nextPeriod(nextPeriod(list.next_period)), locale),
                })}
              </p>
            )}
            <ul className="divide-y border-t first:border-t-0">
              {list.items.map((report) => (
                <li
                  key={report.id}
                  className="flex flex-wrap items-center justify-between gap-3 p-4"
                >
                  <div>
                    <p className="font-semibold text-gray-900 first-letter:uppercase">
                      {formatPeriod(report.period, locale)}
                    </p>
                    <p className="text-sm text-gray-600">{t(`languages.${report.locale}`)}</p>
                  </div>
                  {status(report)}
                </li>
              ))}
            </ul>
          </section>

          <section className="space-y-4 rounded-lg border bg-white p-4 md:p-5">
            <h2 className="font-semibold text-gray-900">{t("settings.title")}</h2>
            <label className="flex flex-wrap items-center gap-3 text-sm text-gray-700">
              {t("settings.language")}
              <select
                value={settings.locale}
                disabled={busy || !settings.can_change_locale}
                onChange={(event) => void change({ locale: event.target.value as ReportLocale })}
                className="rounded-lg border border-gray-300 bg-white px-3 py-1.5 disabled:opacity-50"
              >
                {LOCALES.map((code) => (
                  <option key={code} value={code}>
                    {t(`languages.${code}`)}
                  </option>
                ))}
              </select>
            </label>
            {settings.monthly_email !== null && (
              <label className="flex items-start gap-3 text-sm text-gray-700">
                <input
                  type="checkbox"
                  checked={settings.monthly_email}
                  disabled={busy}
                  onChange={(event) => void change({ monthly_email: event.target.checked })}
                  className="mt-0.5 h-4 w-4"
                />
                <span>
                  {t("settings.email")}
                  <span className="block text-gray-600">{t("settings.emailNote")}</span>
                </span>
              </label>
            )}
          </section>
        </>
      )}
    </div>
  );
}
