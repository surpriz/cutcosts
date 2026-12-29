"use client";

import { useLocale, useTranslations } from "next-intl";
import { formatMoney } from "@/lib/money";
import { providerName } from "@/lib/providers";
import type { InventoryStats } from "@/types";

/** What the cloud provider really billed last month, next to what the listed resources cost. */
export function BillCard({
  bill,
  provider,
}: {
  bill: InventoryStats["last_bill"];
  provider: string;
}) {
  const t = useTranslations("inventory");
  const locale = useLocale();
  if (!bill) return null;
  const month = new Date(`${bill.month}T00:00:00Z`).toLocaleDateString(locale, {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
  return (
    <section className="rounded-2xl border border-gray-200 bg-white p-6 shadow-lg">
      <p className="text-sm font-semibold text-gray-600">{t("bill", { month, provider: providerName(provider) })}</p>
      <p className="mt-1 text-3xl font-extrabold text-gray-900">
        {formatMoney(bill.amount, bill.currency, locale)}
      </p>
      <p className="mt-1 text-sm text-gray-600">{t("billNote")}</p>
    </section>
  );
}
