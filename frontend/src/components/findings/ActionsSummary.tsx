"use client";

import { useLocale, useTranslations } from "next-intl";
import { formatDay } from "@/lib/actions";
import { formatMoney } from "@/lib/money";
import type { ActionPage } from "@/types/actions";
import type { Severity } from "@/types/findings";

const SEVERITIES: readonly Severity[] = ["critical", "high", "medium", "low"];

function points(value: string, locale: string): string {
  return Number(value).toLocaleString(locale, { maximumFractionDigits: 1 });
}

/** Health score, possible savings and open flaws. Same content on every plan. */
export function ActionsSummary({ page }: { page: ActionPage }) {
  const t = useTranslations("priorityActions");
  const locale = useLocale();
  const score = page.health_score;
  const flaws = SEVERITIES.filter((severity) => page.flaws_by_severity[severity] > 0);

  return (
    <dl className="grid gap-4 rounded-lg border bg-white p-4 md:grid-cols-3 md:p-5">
      <div>
        <dt className="text-sm font-medium text-gray-600">{t("score.label")}</dt>
        {score ? (
          <dd className="space-y-1">
            <p className="text-gray-600">
              <span className="text-3xl font-bold text-gray-900">{score.score}</span>{" "}
              {t("score.outOf")}
            </p>
            <p className="text-sm text-gray-600">
              {t("score.breakdown", {
                risk: points(score.risk_penalty, locale),
                waste: points(score.waste_penalty, locale),
              })}
            </p>
            {score.partial && <p className="text-sm text-orange-800">{t("score.partial")}</p>}
            {score.checks_incomplete && (
              <p className="text-sm text-orange-800">{t("score.checksIncomplete")}</p>
            )}
            <p className="text-sm text-gray-600">
              {t("score.date", { date: formatDay(score.date, locale) })}
            </p>
          </dd>
        ) : (
          <dd className="mt-1 text-sm text-gray-600">{t("score.none")}</dd>
        )}
      </div>

      <div>
        <dt className="text-sm font-medium text-gray-600">{t("savings.label")}</dt>
        <dd className="space-y-1">
          {page.total_monthly_saving === null ? (
            <p className="mt-1 text-sm text-gray-600">{t("savings.unknown")}</p>
          ) : (
            <p className="text-3xl font-bold text-gray-900">
              {t("savings.perMonth", {
                amount: formatMoney(page.total_monthly_saving, page.currency, locale, {
                  compact: true,
                }),
              })}
            </p>
          )}
          {page.total_monthly_waste !== null && Number(page.total_monthly_waste) > 0 && (
            <p className="text-sm text-gray-600">
              {t("savings.waste", {
                amount: formatMoney(page.total_monthly_waste, page.currency, locale, {
                  compact: true,
                }),
              })}
            </p>
          )}
          {page.fx_date && (
            <p className="text-sm text-gray-600">
              {t("savings.rate", { date: formatDay(page.fx_date, locale) })}
            </p>
          )}
        </dd>
      </div>

      <div>
        <dt className="text-sm font-medium text-gray-600">{t("flaws.label")}</dt>
        <dd className="mt-1 text-gray-900">
          {flaws.length === 0 ? (
            t("flaws.none")
          ) : (
            <ul>
              {flaws.map((severity) => (
                <li key={severity}>
                  <span className="font-semibold">{page.flaws_by_severity[severity]}</span>{" "}
                  {t(`flaws.${severity}`, { count: page.flaws_by_severity[severity] })}
                </li>
              ))}
            </ul>
          )}
        </dd>
      </div>
    </dl>
  );
}
