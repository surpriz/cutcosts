"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { CheckCircle, Copy, ExternalLink, RefreshCw, ShieldCheck, XCircle } from "lucide-react";
import { AWSTransparency } from "@/components/accounts/AWSTransparency";
import { accountsAPI } from "@/lib/api";
import { useAccountStore } from "@/stores/useAccountStore";
import type { AWSRoleConnectionStart } from "@/types";

interface AWSRoleConnectProps {
  onClose: () => void;
  /** Resume a pending connection: same account, same ExternalId. */
  initial?: { accountId: string; accountName: string };
}

const ACCOUNT_ID = /^\d{12}$/;

function CopyField({ label, value }: { label: string; value: string }) {
  const t = useTranslations("awsRole");
  const [copied, setCopied] = useState(false);
  return (
    <div>
      <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">{label}</p>
      <div className="mt-1 flex items-center gap-2">
        <code className="flex-1 truncate rounded-lg bg-gray-100 px-3 py-2 text-sm text-gray-800">
          {value}
        </code>
        <button
          type="button"
          onClick={async () => {
            await navigator.clipboard.writeText(value);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
          className="inline-flex items-center gap-1 rounded-lg border border-gray-300 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50"
        >
          <Copy className="h-4 w-4" />
          {copied ? t("copied") : t("copy")}
        </button>
      </div>
    </div>
  );
}

/**
 * AWS connection. The transparency screen (V0-05) always comes first, also
 * when resuming a pending connection.
 */
export function AWSRoleConnect(props: AWSRoleConnectProps) {
  const [acknowledged, setAcknowledged] = useState(false);

  if (!acknowledged) {
    return <AWSTransparency onContinue={() => setAcknowledged(true)} onCancel={props.onClose} />;
  }
  return <RoleConnectForm {...props} />;
}

/**
 * Connection by role (V0-04): account id -> CloudFormation -> verify.
 * No access key field, on purpose. Not exported, on purpose too: it holds the
 * launch link, so it must stay behind the transparency screen.
 */
function RoleConnectForm({ onClose, initial }: AWSRoleConnectProps) {
  const t = useTranslations("awsRole");
  const { fetchAccounts } = useAccountStore();
  const [accountName, setAccountName] = useState(initial?.accountName ?? "");
  const [awsAccountId, setAwsAccountId] = useState(initial?.accountId ?? "");
  const [regions, setRegions] = useState("");
  const [start, setStart] = useState<AWSRoleConnectionStart | null>(null);
  const [customArn, setCustomArn] = useState(false);
  const [roleArn, setRoleArn] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);

  // Shown next to the button that failed: the form is taller than the screen.
  const errorMessage = error && (
    <div
      role="alert"
      className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700"
    >
      <XCircle className="mt-0.5 h-5 w-5 flex-shrink-0" />
      <span>{error}</span>
    </div>
  );

  const idValid = ACCOUNT_ID.test(awsAccountId);

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!idValid) {
      setError(t("accountIdInvalid"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await accountsAPI.startAwsRole({
        aws_account_id: awsAccountId,
        account_name: accountName,
        regions: regions
          .split(",")
          .map((r) => r.trim())
          .filter(Boolean),
      });
      setStart(result);
      await fetchAccounts();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleVerify = async () => {
    if (!start) return;
    setBusy(true);
    setError(null);
    try {
      await accountsAPI.verifyAwsRole(start.account.id, customArn ? roleArn.trim() : undefined);
      setConnected(true);
      await fetchAccounts();
    } catch (err) {
      const detail = err instanceof Error ? err.message : "";
      setError(`${t("verifyFailed")} ${detail}`.trim());
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-2xl border-2 border-blue-200 bg-white p-8 shadow-xl space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-gray-900">{t("title")}</h2>
        <p className="mt-2 flex items-start gap-2 text-sm text-gray-600">
          <ShieldCheck className="mt-0.5 h-5 w-5 flex-shrink-0 text-green-600" />
          {t("intro")}
        </p>
      </div>

      {/* Step 1 */}
      <form onSubmit={handleStart} className="space-y-4">
        <h3 className="font-semibold text-gray-900">{t("step1")}</h3>
        <div>
          <label className="mb-1 block text-sm font-medium text-gray-700">{t("accountName")}</label>
          <input
            required
            value={accountName}
            onChange={(e) => setAccountName(e.target.value)}
            placeholder={t("accountNamePlaceholder")}
            disabled={!!start}
            className="w-full rounded-xl border-2 border-gray-300 px-4 py-2 focus:border-blue-500 focus:outline-none"
          />
        </div>
        <div>
          <label className="mb-1 block text-sm font-medium text-gray-700">{t("accountId")}</label>
          <input
            required
            inputMode="numeric"
            value={awsAccountId}
            onChange={(e) => setAwsAccountId(e.target.value.replace(/\D/g, "").slice(0, 12))}
            placeholder="123456789012"
            disabled={!!start}
            className="w-full rounded-xl border-2 border-gray-300 px-4 py-2 font-mono focus:border-blue-500 focus:outline-none"
          />
          <p className="mt-1 text-xs text-gray-500">{t("accountIdHelp")}</p>
        </div>
        <div>
          <label className="mb-1 block text-sm font-medium text-gray-700">{t("regions")}</label>
          <input
            value={regions}
            onChange={(e) => setRegions(e.target.value)}
            placeholder="eu-west-3, eu-west-1"
            disabled={!!start}
            className="w-full rounded-xl border-2 border-gray-300 px-4 py-2 focus:border-blue-500 focus:outline-none"
          />
          <p className="mt-1 text-xs text-gray-500">{t("regionsHelp")}</p>
        </div>
        {!start && errorMessage}
        {!start && (
          <div className="flex gap-3">
            <button
              type="submit"
              disabled={busy || !accountName || !idValid}
              className="flex-1 rounded-xl bg-blue-600 px-6 py-3 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {busy ? <RefreshCw className="mx-auto h-5 w-5 animate-spin" /> : t("start")}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border-2 border-gray-300 px-6 py-3 font-semibold text-gray-700 hover:bg-gray-50"
            >
              {t("cancel")}
            </button>
          </div>
        )}
      </form>

      {/* Step 2 */}
      {start && (
        <div className="space-y-4">
          <h3 className="font-semibold text-gray-900">{t("step2")}</h3>
          {start.launch_url ? (
            <>
              <a
                href={start.launch_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-2 rounded-xl bg-orange-500 px-6 py-3 font-semibold text-white hover:bg-orange-600"
              >
                {t("launch")}
                <ExternalLink className="h-4 w-4" />
              </a>
              <p className="text-sm text-gray-600">
                {t("launchHelp", { accountId: start.account.account_identifier })}
              </p>
            </>
          ) : (
            <p className="text-sm text-amber-700">{t("noLaunchUrl")}</p>
          )}
          <details className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
            <summary className="cursor-pointer font-medium">{t("stackExists.title")}</summary>
            <p className="mt-2">{t("stackExists.fix")}</p>
            <p className="mt-2 font-medium">{t("stackExists.warning")}</p>
          </details>
          <div className="space-y-3 rounded-xl border border-gray-200 p-4">
            <CopyField label={t("externalId")} value={start.external_id} />
            {start.cutcosts_principal_arn && (
              <CopyField label={t("principal")} value={start.cutcosts_principal_arn} />
            )}
            <CopyField label={t("roleName")} value={start.role_name} />
          </div>
        </div>
      )}

      {/* Step 3 */}
      {start && (
        <div className="space-y-4">
          <h3 className="font-semibold text-gray-900">{t("step3")}</h3>
          <label className="flex items-center gap-2 text-sm text-gray-700">
            <input
              type="checkbox"
              checked={customArn}
              onChange={(e) => setCustomArn(e.target.checked)}
            />
            {t("customArn")}
          </label>
          {customArn && (
            <div>
              <label className="mb-1 block text-sm font-medium text-gray-700">{t("roleArn")}</label>
              <input
                value={roleArn}
                onChange={(e) => setRoleArn(e.target.value)}
                placeholder={start.account.role_arn ?? ""}
                className="w-full rounded-xl border-2 border-gray-300 px-4 py-2 font-mono text-sm focus:border-blue-500 focus:outline-none"
              />
            </div>
          )}
          {errorMessage}
          {connected ? (
            <div className="flex items-center justify-between rounded-xl border-2 border-green-200 bg-green-50 p-4">
              <p className="flex items-center gap-2 text-sm font-medium text-green-700">
                <CheckCircle className="h-5 w-5" />
                {t("connected")}
              </p>
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg bg-green-600 px-4 py-2 text-sm font-semibold text-white hover:bg-green-700"
              >
                {t("close")}
              </button>
            </div>
          ) : (
            <div className="flex gap-3">
              <button
                type="button"
                onClick={handleVerify}
                disabled={busy || (customArn && !roleArn.trim())}
                className="flex-1 rounded-xl bg-gradient-to-r from-blue-600 to-purple-600 px-6 py-3 font-semibold text-white disabled:opacity-50"
              >
                {busy ? t("verifying") : t("verify")}
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl border-2 border-gray-300 px-6 py-3 font-semibold text-gray-700 hover:bg-gray-50"
              >
                {t("close")}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
