"use client";

import { Fragment, useState, type ReactNode } from "react";
import { useLocale, useTranslations } from "next-intl";
import { isMinor, MINOR_SAVING } from "@/lib/advice";
import { formatMoney } from "@/lib/money";
import type { OrphanResource } from "@/types";

/** The detections worth reading first; the ones that save next to nothing on demand. */
export function ResourceList({
  resources,
  render,
}: {
  resources: OrphanResource[];
  render: (resource: OrphanResource) => ReactNode;
}) {
  const t = useTranslations("savingsNotice");
  const amount = formatMoney(MINOR_SAVING, "USD", useLocale());
  const [showMinor, setShowMinor] = useState(false);
  const minor = resources.filter(isMinor).length;
  const shown = showMinor ? resources : resources.filter((resource) => !isMinor(resource));

  return (
    <div className="space-y-4">
      {shown.map((resource) => (
        <Fragment key={resource.id}>{render(resource)}</Fragment>
      ))}
      {minor > 0 && (
        <button
          type="button"
          aria-expanded={showMinor}
          onClick={() => setShowMinor(!showMinor)}
          className="w-full rounded-lg border border-dashed border-gray-300 p-4 text-sm font-medium text-gray-700 hover:bg-gray-50"
        >
          {t(showMinor ? "hideMinor" : "showMinor", { count: minor, amount })}
        </button>
      )}
    </div>
  );
}
