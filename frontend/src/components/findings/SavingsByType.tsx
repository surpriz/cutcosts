"use client";

import { useLocale, useTranslations } from "next-intl";
import { formatMoney } from "@/lib/money";
import { useResourceTypeName } from "@/lib/useResourceTypeName";
import type { ActionPage } from "@/types/actions";

/** Possible saving by type of resource. Same content on every plan. */
export function SavingsByType({ page }: { page: ActionPage }) {
  const t = useTranslations("priorityActions.byType");
  const typeName = useResourceTypeName();
  const locale = useLocale();
  if (page.saving_by_resource_type.length === 0) return null;

  return (
    <section className="rounded-lg border bg-white p-4 md:p-5">
      <h2 className="text-sm font-medium text-gray-600">{t("title")}</h2>
      <ul className="mt-2 divide-y">
        {page.saving_by_resource_type.map((line) => (
          <li key={line.resource_type} className="flex justify-between gap-4 py-2 text-sm">
            <span className="text-gray-700">
              {typeName(line.resource_type)} · {t("findings", { count: line.findings })}
            </span>
            <span className="font-semibold text-gray-900">
              {line.monthly_saving === null
                ? t("unknown")
                : t("perMonth", {
                    amount: formatMoney(line.monthly_saving, page.currency, locale),
                  })}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
