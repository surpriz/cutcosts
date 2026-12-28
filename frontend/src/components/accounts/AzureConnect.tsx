"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { CheckCircle, ExternalLink, ShieldCheck, XCircle } from "lucide-react";
import { AzureTransparency } from "@/components/accounts/AzureTransparency";
import { accountsAPI } from "@/lib/api";
import { useAccountStore } from "@/stores/useAccountStore";
import type { AzureConnectionStart } from "@/types";

interface AzureConnectProps {
  onClose: () => void;
  /** Resume a pending connection: same subscription, same code. */
  initial?: { subscriptionId: string; accountName: string };
}

const SUBSCRIPTION_ID = /^[0-9a-f]{8}-([0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const PRIMARY =
  "inline-flex items-center justify-center gap-2 rounded-xl bg-blue-600 px-6 py-3 font-semibold text-white hover:bg-blue-700 disabled:opacity-50";
const SECONDARY =
  "rounded-xl border-2 border-gray-300 px-6 py-3 font-semibold text-gray-700 hover:bg-gray-50";
const INPUT =
  "w-full rounded-xl border-2 border-gray-300 px-4 py-2 focus:border-blue-500 focus:outline-none";

export function AzureError({ children }: { children: React.ReactNode }) {
  return (
    <div
      role="alert"
      className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700"
    >
      <XCircle aria-hidden className="mt-0.5 h-5 w-5 flex-shrink-0" />
      <span>{children}</span>
    </div>
  );
}

/** Steps 3 and 4: deploy the role, then check it. Also shown after the consent. */
export function AzureRoleSteps({
  start,
  deployUrl,
  onClose,
}: {
  start: AzureConnectionStart;
  deployUrl: string;
  onClose: () => void;
}) {
  const t = useTranslations("azureConnect");
  const { fetchAccounts } = useAccountStore();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);

  const handleVerify = async () => {
    setBusy(true);
    setError(null);
    try {
      await accountsAPI.verifyAzure(start.account.id);
      setConnected(true);
      await fetchAccounts();
    } catch (err) {
      setError(`${t("verifyFailed")} ${err instanceof Error ? err.message : ""}`.trim());
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="space-y-4">
        <h3 className="font-semibold text-gray-900">{t("step3")}</h3>
        <a href={deployUrl} target="_blank" rel="noopener noreferrer" className={PRIMARY}>
          {t("deploy")}
          <ExternalLink aria-hidden className="h-4 w-4" />
        </a>
        <p className="text-sm text-gray-600">
          {t("deployHelp", { subscriptionId: start.account.account_identifier })}
        </p>
      </div>

      <div className="space-y-4">
        <h3 className="font-semibold text-gray-900">{t("step4")}</h3>
        {error && <AzureError>{error}</AzureError>}
        {connected && (
          <p
            role="status"
            className="flex items-center gap-2 rounded-xl border-2 border-green-200 bg-green-50 p-4 text-sm font-medium text-green-700"
          >
            <CheckCircle aria-hidden className="h-5 w-5" />
            {t(start.account.connection_method === "legacy_keys" ? "reconnected" : "connected")}
          </p>
        )}
        <div className="flex gap-3">
          {!connected && (
            <button
              type="button"
              onClick={handleVerify}
              disabled={busy}
              className={`${PRIMARY} flex-1`}
            >
              {busy ? t("verifying") : t("verify")}
            </button>
          )}
          <button type="button" onClick={onClose} className={SECONDARY}>
            {t("close")}
          </button>
        </div>
      </div>

      <details className="rounded-xl border border-gray-200 p-4 text-sm text-gray-700">
        <summary className="cursor-pointer font-medium">{t("revokeTitle")}</summary>
        <p className="mt-2">{t("revoke")}</p>
      </details>
    </>
  );
}

/**
 * Azure connection. The transparency screen always comes first, also when
 * resuming a pending connection.
 */
export function AzureConnect(props: AzureConnectProps) {
  const [acknowledged, setAcknowledged] = useState(false);

  if (!acknowledged) {
    return <AzureTransparency onContinue={() => setAcknowledged(true)} onCancel={props.onClose} />;
  }
  return <AzureConnectForm {...props} />;
}

/**
 * Subscription -> consent -> role -> check. No secret field, on purpose. Not
 * exported, on purpose too: it must stay behind the transparency screen.
 */
function AzureConnectForm({ onClose, initial }: AzureConnectProps) {
  const t = useTranslations("azureConnect");
  const { fetchAccounts } = useAccountStore();
  const [accountName, setAccountName] = useState(initial?.accountName ?? "");
  const [subscriptionId, setSubscriptionId] = useState(initial?.subscriptionId ?? "");
  const [regions, setRegions] = useState("");
  const [start, setStart] = useState<AzureConnectionStart | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!SUBSCRIPTION_ID.test(subscriptionId.trim())) {
      setError(t("subscriptionIdInvalid"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const wanted = regions
        .split(",")
        .map((region) => region.trim())
        .filter(Boolean);
      setStart(
        await accountsAPI.startAzure({
          subscription_id: subscriptionId.trim(),
          account_name: accountName,
          regions: wanted.length > 0 ? wanted : undefined,
        })
      );
      await fetchAccounts();
    } catch (err) {
      const unknown = (err as { status?: number }).status === 404;
      if (unknown) setError(t("subscriptionUnknown"));
      else setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6 rounded-2xl border-2 border-blue-200 bg-white p-8 shadow-xl">
      <div>
        <h2 className="text-2xl font-bold text-gray-900">{t("title")}</h2>
        <p className="mt-2 flex items-start gap-2 text-sm text-gray-600">
          <ShieldCheck aria-hidden className="mt-0.5 h-5 w-5 flex-shrink-0 text-green-600" />
          {t("intro")}
        </p>
      </div>

      <form onSubmit={handleStart} className="space-y-4">
        <h3 className="font-semibold text-gray-900">{t("step1")}</h3>
        <label className="block text-sm font-medium text-gray-700">
          {t("accountName")}
          <input
            required
            value={accountName}
            onChange={(e) => setAccountName(e.target.value)}
            placeholder={t("accountNamePlaceholder")}
            disabled={!!start}
            className={`${INPUT} mt-1`}
          />
        </label>
        <div>
          <label className="block text-sm font-medium text-gray-700">
            {t("subscriptionId")}
            <input
              required
              value={subscriptionId}
              onChange={(e) => setSubscriptionId(e.target.value)}
              placeholder="00000000-0000-0000-0000-000000000000"
              disabled={!!start}
              className={`${INPUT} mt-1 font-mono`}
            />
          </label>
          <p className="mt-1 text-xs text-gray-500">{t("subscriptionIdHelp")}</p>
        </div>
        <div>
          <label className="block text-sm font-medium text-gray-700">
            {t("regions")}
            <input
              value={regions}
              onChange={(e) => setRegions(e.target.value)}
              placeholder="westeurope, francecentral"
              disabled={!!start}
              className={`${INPUT} mt-1`}
            />
          </label>
          <p className="mt-1 text-xs text-gray-500">{t("regionsHelp")}</p>
        </div>
        {error && <AzureError>{error}</AzureError>}
        {!start && (
          <div className="flex gap-3">
            <button type="submit" disabled={busy || !accountName} className={`${PRIMARY} flex-1`}>
              {t("start")}
            </button>
            <button type="button" onClick={onClose} className={SECONDARY}>
              {t("cancel")}
            </button>
          </div>
        )}
      </form>

      {start && (
        <div className="space-y-4">
          <h3 className="font-semibold text-gray-900">{t("step2")}</h3>
          <a href={start.consent_url} className={PRIMARY}>
            {t("consent")}
            <ExternalLink aria-hidden className="h-4 w-4" />
          </a>
          <p className="text-sm text-gray-600">{t("consentHelp")}</p>
        </div>
      )}

      {start?.deploy_url && (
        <AzureRoleSteps start={start} deployUrl={start.deploy_url} onClose={onClose} />
      )}
    </div>
  );
}
