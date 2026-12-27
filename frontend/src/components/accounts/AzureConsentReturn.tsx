"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";
import { AzureError, AzureRoleSteps } from "@/components/accounts/AzureConnect";
import { accountsAPI } from "@/lib/api";
import type { AzureConnectionStart } from "@/types";

/** Where Microsoft sends the customer back after the consent page. */
export function AzureConsentReturn() {
  const t = useTranslations("azureConnect");
  const router = useRouter();
  const params = useSearchParams();
  const tenant = params.get("tenant");
  const state = params.get("state");
  // Microsoft adds admin_consent=True to its errors too: look at `error` first.
  const refused = params.get("error") !== null;
  const [start, setStart] = useState<AzureConnectionStart | null>(null);
  const [error, setError] = useState<string | null>(null);
  const sent = useRef(false);

  useEffect(() => {
    if (refused || !tenant || !state || sent.current) return;
    sent.current = true;
    accountsAPI
      .sendAzureConsent({ tenant, state })
      .then(setStart)
      .catch((err) =>
        setError(`${t("return.failed")} ${err instanceof Error ? err.message : ""}`.trim())
      );
  }, [refused, tenant, state, t]);

  let content: React.ReactNode = <p role="status">{t("return.working")}</p>;
  if (refused) content = <AzureError>{t("return.refused")}</AzureError>;
  else if (!tenant || !state) content = <AzureError>{t("return.missing")}</AzureError>;
  else if (error) content = <AzureError>{error}</AzureError>;
  else if (start?.deploy_url) {
    content = (
      <AzureRoleSteps
        start={start}
        deployUrl={start.deploy_url}
        onClose={() => router.push("/dashboard/accounts")}
      />
    );
  }

  return (
    <div className="space-y-6 rounded-2xl border-2 border-blue-200 bg-white p-8 shadow-xl">
      <h1 className="text-2xl font-bold text-gray-900">{t("title")}</h1>
      {content}
      <Link
        href="/dashboard/accounts"
        className="inline-block text-sm font-medium text-blue-700 hover:underline"
      >
        {t("return.back")}
      </Link>
    </div>
  );
}
