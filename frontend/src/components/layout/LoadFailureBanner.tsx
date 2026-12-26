"use client";

import { useEffect } from "react";
import { usePathname } from "next/navigation";
import { useTranslations } from "next-intl";
import { AlertTriangle } from "lucide-react";
import { useLoadFailureStore } from "@/stores/useLoadFailureStore";

/** An empty list after a failed request must not read as "nothing found". */
export function LoadFailureBanner() {
  const t = useTranslations("loadFailure");
  const pathname = usePathname();
  const { failed, clear } = useLoadFailureStore();

  // A new screen loads its own data. Runs when leaving, not on arrival: the
  // screen's own requests may already have failed by then.
  useEffect(() => clear, [pathname, clear]);

  if (!failed) return null;
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-3 border-b border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900"
    >
      <AlertTriangle className="h-4 w-4 flex-shrink-0" />
      <p>{t("message")}</p>
      <button
        type="button"
        onClick={() => window.location.reload()}
        className="font-semibold underline"
      >
        {t("reload")}
      </button>
    </div>
  );
}
