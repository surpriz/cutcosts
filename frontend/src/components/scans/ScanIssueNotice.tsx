import { useTranslations } from "next-intl";
import { AlertTriangle, XCircle } from "lucide-react";
import type { Scan } from "@/types";

const DENIED = /AccessDenied|UnauthorizedOperation|Unauthorized/;

/**
 * What went wrong in a scan. A completed scan can carry a message too: its
 * results stand, but some checks could not run and prove nothing.
 */
export function ScanIssueNotice({ scan }: { scan: Pick<Scan, "status" | "error_message"> }) {
  const t = useTranslations("scanIssue");
  if (!scan.error_message) return null;

  if (scan.status !== "completed") {
    return (
      <div className="mt-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
        <p className="flex items-center gap-2 font-semibold">
          <XCircle className="h-4 w-4" />
          {t("failed")}
        </p>
        <p className="ml-6 mt-1">{scan.error_message}</p>
      </div>
    );
  }

  const controls = scan.error_message.match(/\b[A-Z]+-\d+\b/g) ?? [];
  return (
    <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
      <p className="flex items-center gap-2 font-semibold">
        <AlertTriangle className="h-4 w-4" />
        {t("incomplete", { count: controls.length || 1 })}
      </p>
      <div className="ml-6 mt-1 space-y-1">
        <p>{t("resultsStand")}</p>
        {DENIED.test(scan.error_message) && <p>{t("denied")}</p>}
        <p className="text-xs">{scan.error_message}</p>
      </div>
    </div>
  );
}
