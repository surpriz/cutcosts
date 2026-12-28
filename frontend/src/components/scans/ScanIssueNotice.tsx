import { useTranslations } from "next-intl";
import { AlertTriangle, XCircle } from "lucide-react";
import { RoleUpdateSteps } from "@/components/scans/RoleUpdateSteps";
import type { Scan } from "@/types";

/** Written by backend/app/services/interrupted_scans.py. */
export const INTERRUPTED = /^Interrupted on our side/;
/** Azure checks left out on purpose, written by _blocked_checks_note in tasks.py. */
const LEFT_OUT = /(?:^|\. |\) |… )Not checked, because it would need keys or access to your data: (.+)\.$/;
/** The customer removed the Azure role, or it is not the one of this account. */
const AZURE_REFUSED = /has no access to this subscription|does not carry the code of this account/;
const DENIED = /AccessDenied|UnauthorizedOperation|Unauthorized/;
/** Encrypted with a key of the customer: expected, and nothing to update. */
const CUSTOMER_KEY = /CustomerManagedKey/;
/** A read the CutCosts role should allow on Azure. */
const DENIED_AZURE = /AuthorizationFailed/;
/**
 * Checks whose permission is written in our template and came after its first
 * version. Refused, they mean one thing: the customer's stack is out of date.
 */
const OUTDATED_ROLE = /\b(AWS-12|AWS-20) \([^)]*(?:AccessDenied|Unauthorized)/g;

/**
 * What went wrong in a scan. A completed scan can carry a message too: its
 * results stand, but some checks could not run and prove nothing.
 */
export function ScanIssueNotice({
  scan,
}: {
  scan: Pick<Scan, "status" | "error_message" | "cloud_account_id">;
}) {
  const t = useTranslations("scanIssue");
  if (!scan.error_message) return null;

  if (scan.status !== "completed") {
    let reason = scan.error_message;
    if (INTERRUPTED.test(reason)) reason = t("interrupted");
    else if (AZURE_REFUSED.test(reason)) reason = t("azureRefused");
    return (
      <div className="mt-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
        <p className="flex items-center gap-2 font-semibold">
          <XCircle className="h-4 w-4" />
          {t("failed")}
        </p>
        <p className="ml-6 mt-1">{reason}</p>
      </div>
    );
  }

  const outdated = Array.from(scan.error_message.matchAll(OUTDATED_ROLE), (match) => match[1]);
  const leftOut = scan.error_message.match(LEFT_OUT)?.[1]?.split(", ") ?? [];
  const refused = scan.error_message.match(/\b[A-Z]+-\d+\b/g) ?? [];
  const missing = refused.length + leftOut.length;
  return (
    <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
      <p className="flex items-center gap-2 font-semibold">
        <AlertTriangle className="h-4 w-4" />
        {t("incomplete", { count: missing || 1 })}
      </p>
      <div className="ml-6 mt-1 space-y-1">
        {(refused.length > 0 || leftOut.length === 0) && <p>{t("resultsStand")}</p>}
        {leftOut.length > 0 && <p>{t("leftOut")}</p>}
        {DENIED.test(scan.error_message) && <p>{t("denied")}</p>}
        {CUSTOMER_KEY.test(scan.error_message) && <p>{t("customerKey")}</p>}
        {DENIED_AZURE.test(scan.error_message) && <p>{t("deniedAzure")}</p>}
        {outdated.length > 0 && (
          <RoleUpdateSteps accountId={scan.cloud_account_id} controls={outdated.join(", ")} />
        )}
        <p className="text-xs">{scan.error_message}</p>
      </div>
    </div>
  );
}
