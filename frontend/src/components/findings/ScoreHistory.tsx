"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatDay } from "@/lib/actions";
import { findingsAPI } from "@/lib/api";
import { formatMoney } from "@/lib/money";
import { weekSlots, type WeekSlot } from "@/lib/scoreHistory";
import type { ScoreChange, ScoreHistory as History, ScorePoint } from "@/types/scoreHistory";

const LINE_COLOR = "#2563EB"; // blue-600
const PARTIAL_COLOR = "#C2410C"; // orange-700

/** A partial score is a hollow circle: seen without relying on color. */
function ScoreDot({ cx, cy, payload }: { cx?: number; cy?: number; payload?: WeekSlot }) {
  if (cx == null || cy == null || !payload?.point) return <g />;
  const { partial } = payload.point;
  return (
    <circle
      cx={cx}
      cy={cy}
      r={partial ? 5 : 4}
      fill={partial ? "#FFFFFF" : LINE_COLOR}
      stroke={partial ? PARTIAL_COLOR : "#FFFFFF"}
      strokeWidth={2}
      data-testid={partial ? "partial-dot" : "score-dot"}
    />
  );
}

function ChangeLine({ change }: { change: ScoreChange }) {
  const t = useTranslations("scoreHistory");
  const locale = useLocale();
  if (change.comparison !== "compared" || change.delta === null) {
    return <p className="text-sm text-gray-700">{t(`comparison.${change.comparison}`)}</p>;
  }
  const { delta, reason } = change;
  const text = {
    findings_resolved: () => t("reason.findingsResolved", { count: change.findings_resolved }),
    new_findings: () => t("reason.newFindings", { count: change.new_findings }),
    savings_realized: () =>
      change.savings_realized === null
        ? t("reason.savingsUnknown")
        : t("reason.savingsRealized", {
            amount: formatMoney(change.savings_realized, change.currency, locale),
          }),
    other: () => t("reason.other"),
  };
  return (
    <div>
      <p className="font-semibold text-gray-900">
        {delta === 0
          ? t("delta.same")
          : t(delta > 0 ? "delta.up" : "delta.down", { count: Math.abs(delta) })}
      </p>
      {reason && <p className="text-sm text-gray-700">{text[reason]()}</p>}
    </div>
  );
}

function PointNotes({ point }: { point: ScorePoint }) {
  const t = useTranslations("scoreHistory");
  return (
    <>
      {point.partial && <span className="block text-orange-800">{t("partial")}</span>}
      {point.checks_incomplete && (
        <span className="block text-orange-800">{t("checksIncomplete")}</span>
      )}
    </>
  );
}

function PointTooltip({ active, payload }: { active?: boolean; payload?: { payload: WeekSlot }[] }) {
  const t = useTranslations("scoreHistory");
  const locale = useLocale();
  const point = payload?.[0]?.payload.point;
  if (!active || !point) return null;
  return (
    <div className="max-w-[14rem] whitespace-normal rounded-lg border bg-white p-2 text-sm shadow">
      <p className="font-semibold text-gray-900">{t("outOf", { score: point.score })}</p>
      <p className="text-gray-600">{t("scanOf", { date: formatDay(point.date, locale) })}</p>
      <PointNotes point={point} />
    </div>
  );
}

/**
 * One score per week with a scan (V1-02), and why it moved since last week.
 *
 * Free: an invitation, the API only returns the latest score. Paid: the curve.
 * `refreshKey` changes when a new score is stored.
 */
export function ScoreHistory({ refreshKey }: { refreshKey: string }) {
  const t = useTranslations("scoreHistory");
  const tFindings = useTranslations("findings");
  const locale = useLocale();
  const [history, setHistory] = useState<History | null>(null);
  const [failed, setFailed] = useState(false);

  // Only the latest request may write.
  const lastRequest = useRef(0);
  const load = useCallback(async () => {
    const request = ++lastRequest.current;
    try {
      const result = await findingsAPI.scoreHistory();
      if (request !== lastRequest.current) return;
      setHistory(result);
      setFailed(false);
    } catch {
      if (request === lastRequest.current) setFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  if (!failed && (!history || history.points.length === 0)) return null;

  const slots = history ? weekSlots(history.points) : [];
  const somePartial = history?.points.some((point) => point.partial);
  const someGap = slots.some((slot) => slot.point === null);

  return (
    <section
      aria-labelledby="score-history-title"
      className="space-y-3 rounded-lg border bg-white p-4 md:p-5"
    >
      <h2 id="score-history-title" className="text-sm font-medium text-gray-600">
        {t("title")}
      </h2>

      {failed || !history ? (
        <p className="text-sm text-red-800">
          {t("loadError")}{" "}
          <button type="button" onClick={() => void load()} className="font-semibold underline">
            {tFindings("retry")}
          </button>
        </p>
      ) : history.redacted ? (
        <p className="text-sm text-gray-700">
          {t("paidOnly")}{" "}
          <Link href="/pricing" className="font-semibold text-blue-700 underline">
            {tFindings("upgrade")}
          </Link>
        </p>
      ) : (
        <>
          {history.change && <ChangeLine change={history.change} />}
          <div className="h-48" aria-hidden="true">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={slots} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="#E5E7EB" />
                <XAxis
                  dataKey="week"
                  tickFormatter={(week: string) => formatDay(week, locale)}
                  tick={{ fontSize: 12, fill: "#4B5563" }}
                  tickLine={false}
                  minTickGap={32}
                  padding={{ left: 16, right: 16 }}
                />
                <YAxis
                  domain={[0, 100]}
                  ticks={[0, 25, 50, 75, 100]}
                  width={36}
                  tick={{ fontSize: 12, fill: "#4B5563" }}
                  tickLine={false}
                  axisLine={false}
                />
                <Tooltip content={<PointTooltip />} />
                {/* Straight segments, cut on a week without a scan and between
                    a partial and a full score. */}
                {(["full", "partial"] as const).map((key) => (
                  <Line
                    key={key}
                    type="linear"
                    dataKey={key}
                    connectNulls={false}
                    stroke={key === "partial" ? PARTIAL_COLOR : LINE_COLOR}
                    strokeWidth={2}
                    strokeDasharray={key === "partial" ? "4 4" : undefined}
                    dot={<ScoreDot />}
                    activeDot={false}
                    isAnimationActive={false}
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          </div>
          {somePartial && (
            <p className="flex items-center gap-2 text-sm text-gray-700">
              <span
                aria-hidden="true"
                className="inline-block h-3 w-3 shrink-0 rounded-full border-2 bg-white"
                style={{ borderColor: PARTIAL_COLOR }}
              />
              {t("partial")}
            </p>
          )}
          {someGap && <p className="text-sm text-gray-600">{t("gap")}</p>}
          <details className="text-sm text-gray-700">
            <summary className="cursor-pointer font-medium">{t("table.show")}</summary>
            <table className="mt-2 w-full text-left">
              <thead>
                <tr className="text-gray-600">
                  <th scope="col" className="py-1 pr-4 font-medium">
                    {t("table.week")}
                  </th>
                  <th scope="col" className="py-1 pr-4 font-medium">
                    {t("table.scan")}
                  </th>
                  <th scope="col" className="py-1 font-medium">
                    {t("table.score")}
                  </th>
                </tr>
              </thead>
              <tbody>
                {[...slots].reverse().map(({ week, point }) => (
                  <tr key={week} className="border-t align-top">
                    <td className="py-1 pr-4">{formatDay(week, locale)}</td>
                    <td className="py-1 pr-4">
                      {point ? formatDay(point.date, locale) : t("table.noScan")}
                    </td>
                    <td className="py-1">
                      {point ? (
                        <>
                          {point.score}
                          <PointNotes point={point} />
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
    </section>
  );
}
