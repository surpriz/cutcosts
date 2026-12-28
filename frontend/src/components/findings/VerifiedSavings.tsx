"use client";

import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { ArrowRight } from "lucide-react";
import {
  Bar,
  BarChart,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatDay, readFixGuidance } from "@/lib/actions";
import { CHART_COLORS } from "@/lib/chartHelpers";
import { providerName } from "@/lib/providers";
import { useResourceTypeName } from "@/lib/useResourceTypeName";
import { formatMoney } from "@/lib/money";
import { HOME_PATH } from "@/lib/routes";
import { byRegion, verifiedSavings, type VerifiedSaving } from "@/lib/verifiedSavings";
import type { ActionPage } from "@/types/actions";

const COLORS = Object.values(CHART_COLORS);

function Figure({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-lg border bg-white p-4 md:p-5">
      <dt className="text-sm font-medium text-gray-600">{label}</dt>
      <dd className="mt-1 text-3xl font-bold text-gray-900">{value}</dd>
      {note && <dd className="mt-1 text-sm text-gray-600">{note}</dd>}
    </div>
  );
}

/**
 * The savings of the priority actions, drawn: how much, where, why and since
 * when. Same source, so the two screens can never disagree.
 */
export function VerifiedSavings({ page }: { page: ActionPage }) {
  const t = useTranslations("verifiedSavings");
  const typeName = useResourceTypeName();
  const locale = useLocale();
  const money = (amount: number) => formatMoney(amount, page.currency, locale);
  const savings = verifiedSavings(page);
  const types = page.saving_by_resource_type
    .filter((line) => Number(line.monthly_saving) > 0)
    .map((line) => ({
      name: typeName(line.resource_type),
      value: Number(line.monthly_saving),
    }));
  const regions = byRegion(savings);
  const total = page.total_monthly_saving === null ? null : Number(page.total_monthly_saving);
  const lost = savings.reduce((sum, saving) => sum + saving.lost, 0);

  if (types.length === 0) {
    return (
      <section className="rounded-lg border bg-white p-6">
        <h2 className="text-lg font-semibold text-gray-900">{t("title")}</h2>
        <p className="mt-2 text-gray-600">{t("none")}</p>
      </section>
    );
  }

  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-lg font-semibold text-gray-900">{t("title")}</h2>
        <p className="text-sm text-gray-600">{t("intro")}</p>
      </div>

      <dl className="grid gap-4 md:grid-cols-3">
        <Figure
          label={t("monthly")}
          value={total === null ? t("unknown") : money(total)}
          note={t("count", { count: page.saving_by_resource_type.reduce((n, l) => n + l.findings, 0) })}
        />
        <Figure label={t("yearly")} value={total === null ? t("unknown") : money(total * 12)} />
        {!page.redacted && <Figure label={t("lost")} value={money(lost)} note={t("lostNote")} />}
      </dl>

      <div className="grid gap-4 lg:grid-cols-2">
        <figure className="rounded-lg border bg-white p-4">
          <figcaption className="text-sm font-medium text-gray-700">{t("byType")}</figcaption>
          <div className="h-56">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={types} dataKey="value" nameKey="name" innerRadius={48} outerRadius={84}>
                  {types.map((type, index) => (
                    <Cell key={type.name} fill={COLORS[index % COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip formatter={(value) => money(Number(value))} />
              </PieChart>
            </ResponsiveContainer>
          </div>
          <ul className="space-y-1 text-sm">
            {types.map((type, index) => (
              <li key={type.name} className="flex justify-between gap-4">
                <span className="flex items-center gap-2 text-gray-700">
                  <span
                    aria-hidden
                    className="h-3 w-3 rounded-sm"
                    style={{ backgroundColor: COLORS[index % COLORS.length] }}
                  />
                  {type.name}
                </span>
                <span className="font-semibold text-gray-900">{money(type.value)}</span>
              </li>
            ))}
          </ul>
        </figure>

        {regions.length > 0 && (
          <figure className="rounded-lg border bg-white p-4">
            <figcaption className="text-sm font-medium text-gray-700">{t("byRegion")}</figcaption>
            <div className="h-72">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={regions} margin={{ top: 16, right: 8, left: 8 }}>
                  <XAxis dataKey="name" fontSize={12} />
                  <YAxis fontSize={12} width={70} tickFormatter={(value) => money(Number(value))} />
                  <Tooltip formatter={(value) => money(Number(value))} />
                  <Bar dataKey="value" name={t("monthly")} fill={CHART_COLORS.info} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </figure>
        )}
      </div>

      <ul className="space-y-3">
        {savings.map((saving) => (
          <SavingRow key={saving.action.finding.id} saving={saving} money={money} />
        ))}
      </ul>

      <Link
        href={HOME_PATH}
        className="inline-flex items-center gap-1 font-semibold text-blue-700 underline"
      >
        {t(page.redacted ? "seeAll" : "fix")}
        <ArrowRight className="h-4 w-4" />
      </Link>
    </section>
  );
}

function SavingRow({
  saving,
  money,
}: {
  saving: VerifiedSaving;
  money: (amount: number) => string;
}) {
  const t = useTranslations("verifiedSavings");
  const typeName = useResourceTypeName();
  const locale = useLocale();
  const { finding } = saving.action;
  const title = locale === "fr" ? finding.title_fr : finding.title_en;
  const date = formatDay(finding.first_seen_at.slice(0, 10), locale);
  const guidance = finding.redacted ? null : readFixGuidance(finding.fix_guidance, locale);

  return (
    <li className="rounded-lg border bg-white p-4 md:p-5">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="min-w-0 flex-1">
          <p className="break-words font-semibold text-gray-900">
            {finding.redacted ? title : (finding.resource_name ?? finding.resource_identifier)}
          </p>
          <p className="text-sm text-gray-600">
            {providerName(finding.provider)} · {typeName(finding.resource_type)}
            {!finding.redacted && finding.region && ` · ${finding.region}`}
          </p>
        </div>
        <p className="text-lg font-bold text-gray-900">
          {t("perMonth", { amount: money(saving.monthly) })}
        </p>
      </div>
      {!finding.redacted && (
        <div className="mt-2 space-y-1 text-sm text-gray-700">
          {guidance && (
            <>
              <p>{guidance.why}</p>
              <p className="font-medium">{guidance.summary}</p>
            </>
          )}
          <p className="text-gray-600">
            {saving.days > 0
              ? t("since", { date, amount: money(saving.lost) })
              : t("sinceToday", { date })}
          </p>
        </div>
      )}
    </li>
  );
}
