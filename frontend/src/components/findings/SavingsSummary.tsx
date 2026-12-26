"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { ActionsSummary } from "@/components/findings/ActionsSummary";
import { SavingsByType } from "@/components/findings/SavingsByType";
import { findingsAPI } from "@/lib/api";
import type { ActionPage } from "@/types/actions";

/**
 * Score, savings and flaws, from the same source as the priority actions: the
 * only savings figure the product shows. Older screens must not add up their own.
 */
export function SavingsSummary() {
  const t = useTranslations("savingsNotice");
  const [page, setPage] = useState<ActionPage | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let current = true;
    findingsAPI.listPriorityActions(1, 0).then(
      (result) => current && setPage(result),
      () => current && setFailed(true)
    );
    return () => {
      current = false;
    };
  }, []);

  if (failed) return <p className="text-sm text-gray-600">{t("unavailable")}</p>;
  if (!page) return <div className="h-32 animate-pulse rounded-lg bg-gray-200" />;
  return (
    <div className="space-y-4 text-left">
      <ActionsSummary page={page} />
      <SavingsByType page={page} />
    </div>
  );
}
