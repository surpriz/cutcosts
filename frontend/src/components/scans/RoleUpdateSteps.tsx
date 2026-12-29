"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { Copy, ExternalLink } from "lucide-react";
import { accountsAPI } from "@/lib/api";
import type { AWSRoleUpdate } from "@/types";

/** How to update the stack of an account whose role lacks a permission. */
export function RoleUpdateSteps({ accountId, controls }: { accountId: string; controls: string }) {
  const t = useTranslations("scanIssue.roleUpdate");
  const [update, setUpdate] = useState<AWSRoleUpdate | null>(null);
  const [failed, setFailed] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let current = true;
    accountsAPI
      .awsRoleUpdate(accountId)
      .then((answer) => current && setUpdate(answer))
      .catch(() => current && setFailed(true));
    return () => {
      current = false;
    };
  }, [accountId]);

  return (
    <div className="mt-2 rounded-lg border border-amber-300 bg-white p-3">
      <p className="font-semibold">{t("title", { controls })}</p>
      <p className="mt-1">{t("why")}</p>
      {failed && <p className="mt-2">{t("unavailable")}</p>}
      {update && (
        <>
          <ol className="mt-2 list-decimal space-y-2 pl-5">
            <li>{t("step1", { stack: update.stack_name })}</li>
            <li>
              {t("step2")}
              <span className="mt-1 flex items-center gap-2">
                <code className="min-w-0 flex-1 break-all rounded bg-gray-100 px-2 py-1 text-xs text-gray-800">
                  {update.template_url}
                </code>
                <button
                  type="button"
                  onClick={async () => {
                    await navigator.clipboard.writeText(update.template_url);
                    setCopied(true);
                  }}
                  className="inline-flex items-center gap-1 rounded border border-gray-300 px-2 py-1 text-xs text-gray-700 hover:bg-gray-50"
                >
                  <Copy className="h-3 w-3" />
                  {copied ? t("copied") : t("copy")}
                </button>
              </span>
            </li>
            <li>{t("step3")}</li>
          </ol>
          <a
            href={update.console_url}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-3 inline-flex items-center gap-1 font-semibold underline"
          >
            <ExternalLink className="h-4 w-4" />
            {t("open")}
          </a>
        </>
      )}
    </div>
  );
}
