"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { BarChart3, Loader2 } from "lucide-react";

export const REFRESH_MS = 20_000;

/**
 * The inventory ends a few minutes after the scan. Until then, say so and look
 * again on its own, instead of telling the customer that nothing was found.
 */
export function InventoryStatus({
  pending,
  empty,
  onRefresh,
}: {
  pending: boolean;
  empty: boolean;
  onRefresh: () => void;
}) {
  const t = useTranslations("inventory");

  useEffect(() => {
    if (!pending) return;
    const timer = setInterval(onRefresh, REFRESH_MS);
    return () => clearInterval(timer);
  }, [pending, onRefresh]);

  if (pending) {
    return (
      <div
        role="status"
        className="flex items-start gap-3 rounded-2xl border border-blue-200 bg-blue-50 p-6 text-blue-900"
      >
        <Loader2 className="mt-0.5 h-5 w-5 shrink-0 animate-spin" />
        <div>
          <p className="font-semibold">{t("pendingTitle")}</p>
          <p className="mt-1 text-sm">{t(empty ? "pendingEmpty" : "pendingOlder")}</p>
        </div>
      </div>
    );
  }
  if (!empty) return null;
  return (
    <div className="rounded-2xl border border-gray-200 bg-white p-12 text-center shadow-lg">
      <BarChart3 className="mx-auto mb-4 h-16 w-16 text-gray-400" />
      <h3 className="mb-2 text-xl font-bold text-gray-900">{t("emptyTitle")}</h3>
      <p className="mb-6 text-gray-600">{t("emptyBody")}</p>
      <Link
        href="/dashboard/scans"
        className="inline-flex items-center rounded-lg bg-blue-600 px-6 py-3 font-semibold text-white hover:bg-blue-700"
      >
        {t("scan")}
      </Link>
    </div>
  );
}
