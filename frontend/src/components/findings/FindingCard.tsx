"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { Lock } from "lucide-react";
import { findingsAPI } from "@/lib/api";
import {
  availableStatusActions,
  resourceLabel,
  snoozeUntil,
  UNASSIGNED_OWNER,
} from "@/lib/findings";
import { formatMoney } from "@/lib/money";
import { readFixGuidance } from "@/lib/actions";
import { providerName } from "@/lib/providers";
import { useResourceTypeName } from "@/lib/useResourceTypeName";
import type { PriorityAction } from "@/types/actions";
import type {
  CorrectedResource,
  Environment,
  Finding,
  ManualFindingStatus,
} from "@/types/findings";
import { ENVIRONMENTS } from "@/types/findings";

const SNOOZE_DAYS = [7, 30, 90] as const;

const SEVERITY_STYLE: Record<Finding["severity"], string> = {
  critical: "bg-red-100 text-red-800 border-red-200",
  high: "bg-orange-100 text-orange-800 border-orange-200",
  medium: "bg-yellow-100 text-yellow-800 border-yellow-200",
  low: "bg-gray-100 text-gray-700 border-gray-200",
};

const STATUS_STYLE: Record<Finding["status"], string> = {
  open: "bg-blue-50 text-blue-700",
  acknowledged: "bg-indigo-50 text-indigo-700",
  snoozed: "bg-purple-50 text-purple-700",
  resolved: "bg-green-50 text-green-700",
  ignored: "bg-gray-100 text-gray-600",
};

interface FindingCardProps {
  /** Set when the user has several accounts. */
  accountName?: string;
  finding: Finding;
  /** Set in the action list: amount in the organization's currency, flaws closed. */
  action?: PriorityAction;
  /** Status changed: the list reloads, the finding may leave the current view. */
  onStatusChanged: (finding: Finding) => void;
  /** Environment or owner corrected: every finding of the resource follows. */
  onResourceCorrected: (resource: CorrectedResource) => void;
  /** Public demo: everything is shown, nothing can be changed. */
  readOnly?: boolean;
  /** Show the correction outside the list of actions too. */
  showFix?: boolean;
}

type Pending = { kind: "snooze" } | { kind: "ignore" } | null;

export function FindingCard({
  finding,
  action,
  onStatusChanged,
  onResourceCorrected,
  readOnly = false,
  showFix = false,
  accountName,
}: FindingCardProps) {
  const t = useTranslations("findings");
  const tAction = useTranslations("priorityActions");
  const typeName = useResourceTypeName();
  const locale = useLocale();
  const [pending, setPending] = useState<Pending>(null);
  const [snoozeDays, setSnoozeDays] = useState<number>(SNOOZE_DAYS[0]);
  const [reason, setReason] = useState("");
  // Null on a free plan: the API sends a preview without these fields.
  const detail = finding.redacted ? null : finding;
  const unassigned = detail?.owner === UNASSIGNED_OWNER;
  const savedOwner = unassigned ? "" : (detail?.owner ?? "");
  const [owner, setOwner] = useState(savedOwner);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: "error" | "ok"; text: string } | null>(null);

  const title = locale === "fr" ? finding.title_fr : finding.title_en;
  // Same amount, but converted when the card is an action.
  const money = action ?? finding;
  const saving = Number(money.monthly_saving);
  const guidance = (action || showFix) && detail ? readFixGuidance(detail.fix_guidance, locale) : null;

  async function run<T>(action: () => Promise<T>, done: (value: T) => void) {
    setBusy(true);
    setMessage(null);
    try {
      done(await action());
      setMessage({ tone: "ok", text: t("saved") });
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      setMessage({ tone: "error", text: t("saveError", { detail }) });
    } finally {
      setBusy(false);
    }
  }

  function changeStatus(status: ManualFindingStatus) {
    if (status === "snoozed" && pending?.kind !== "snooze") return setPending({ kind: "snooze" });
    if (status === "ignored" && pending?.kind !== "ignore") return setPending({ kind: "ignore" });
    if (status === "ignored" && !reason.trim()) {
      return setMessage({ tone: "error", text: t("reasonRequired") });
    }
    void run(
      () =>
        findingsAPI.changeFindingStatus(finding.id, {
          status,
          reason: status === "ignored" ? reason.trim() : undefined,
          snoozed_until: status === "snoozed" ? snoozeUntil(snoozeDays) : undefined,
        }),
      (updated) => {
        setPending(null);
        setReason("");
        onStatusChanged(updated);
      },
    );
  }

  function changeEnvironment(environment: Environment) {
    if (!detail) return;
    void run(
      () => findingsAPI.correctResource(detail.resource_pk, { environment }),
      onResourceCorrected,
    );
  }

  function saveOwner() {
    if (!detail) return;
    if (!owner.trim()) return setMessage({ tone: "error", text: t("owner.required") });
    void run(
      () => findingsAPI.correctResource(detail.resource_pk, { owner: owner.trim() }),
      onResourceCorrected,
    );
  }

  return (
    <article className="rounded-lg border bg-white p-4 md:p-5 shadow-sm space-y-4">
      <header className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`rounded-full border px-2 py-0.5 text-xs font-semibold ${SEVERITY_STYLE[finding.severity]}`}
            >
              {t(`severity.${finding.severity}`)}
            </span>
            <span className="text-xs font-medium uppercase tracking-wide text-gray-500">
              {t(`actionType.${finding.action_type}`)} · {finding.control_id}
              {accountName && ` · ${accountName}`}
            </span>
            <span
              className={`rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[finding.status]}`}
            >
              {t(`status.${finding.status}`)}
            </span>
          </div>
          <h3 className="text-base font-semibold text-gray-900 break-words">
            {guidance?.summary ?? title}
          </h3>
          {guidance && <p className="text-sm text-gray-700">{title}</p>}
          <p className="text-sm text-gray-600 break-all">
            {providerName(finding.provider)} · {typeName(finding.resource_type)} ·{" "}
            {detail ? (
              resourceLabel(detail)
            ) : (
              <>
                <span aria-hidden="true">{finding.resource_identifier}</span>{" "}
                {t("hiddenResource")}
              </>
            )}
          </p>
        </div>
        <div className="text-left sm:text-right">
          <p className="text-lg font-bold text-gray-900">
            {saving > 0
              ? t("saving", { amount: formatMoney(money.monthly_saving, money.currency, locale) })
              : t("noSaving")}
          </p>
          {action && action.closes.length > 0 && (
            <p className="text-sm font-medium text-green-700">
              {tAction("closes", { count: action.closes.length })}
            </p>
          )}
        </div>
      </header>

      {action && action.closes.length > 0 && (
        <ul className="space-y-1 text-sm text-gray-700">
          {action.closes.map((flaw) => (
            <li key={flaw.control_id}>
              {locale === "fr" ? flaw.title_fr : flaw.title_en} (
              {t(`severity.${flaw.severity}`).toLowerCase()})
            </li>
          ))}
        </ul>
      )}

      {guidance && (
        <details className="rounded-lg bg-gray-50 p-3 text-sm text-gray-800">
          <summary className="cursor-pointer font-medium">{tAction("howTo")}</summary>
          <div className="mt-3 space-y-3">
            <p>{guidance.why}</p>
            {!guidance.reversible && (
              <p className="font-medium text-orange-800">{tAction("irreversible")}</p>
            )}
            {guidance.prerequisites.length > 0 && (
              <div>
                <p className="font-medium">{tAction("before")}</p>
                <ul className="list-disc pl-5">
                  {guidance.prerequisites.map((step) => (
                    <li key={step}>{step}</li>
                  ))}
                </ul>
              </div>
            )}
            <pre className="overflow-x-auto rounded bg-gray-900 p-3 text-xs text-gray-100">
              {guidance.cli}
            </pre>
          </div>
        </details>
      )}

      {finding.status === "snoozed" && finding.snoozed_until && (
        <p className="text-sm text-purple-700">
          {t("snoozedUntil", {
            date: new Date(`${finding.snoozed_until}Z`).toLocaleDateString(locale),
          })}
        </p>
      )}
      {finding.status === "ignored" && detail?.ignore_reason && (
        <p className="text-sm text-gray-600">
          {t("ignoredBecause", { reason: detail.ignore_reason })}
        </p>
      )}
      {finding.status === "resolved" && (
        <p className="text-sm text-green-700">{t("resolvedNote")}</p>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block text-sm">
          <span className="flex items-center gap-1 font-medium text-gray-700">
            {t("environment.label")}
            {detail?.environment_locked && (
              <Lock className="h-3.5 w-3.5 text-gray-400" aria-label={t("environment.locked")} />
            )}
          </span>
          <select
            className="mt-1 block w-full rounded-lg border border-gray-300 px-3 py-2 disabled:bg-gray-50"
            value={finding.environment}
            disabled={!detail || busy || readOnly}
            onChange={(event) => changeEnvironment(event.target.value as Environment)}
          >
            {ENVIRONMENTS.map((environment) => (
              <option key={environment} value={environment}>
                {t(`environment.${environment}`)}
              </option>
            ))}
          </select>
        </label>

        <div className="text-sm">
          <span className="flex items-center gap-1 font-medium text-gray-700">
            {t("owner.label")}
            {detail?.owner_locked && (
              <Lock className="h-3.5 w-3.5 text-gray-400" aria-label={t("owner.locked")} />
            )}
          </span>
          {detail ? (
            <form
              className="mt-1 flex gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                saveOwner();
              }}
            >
              <input
                className="block w-full rounded-lg border border-gray-300 px-3 py-2"
                value={owner}
                maxLength={255}
                placeholder={t(unassigned ? "owner.unassigned" : "owner.placeholder")}
                aria-label={t("owner.label")}
                onChange={(event) => setOwner(event.target.value)}
                disabled={busy || readOnly}
              />
              {!readOnly && (
                <button
                  type="submit"
                  disabled={busy || owner.trim() === savedOwner}
                  className="rounded-lg border border-gray-300 px-3 py-2 font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50"
                >
                  {t("owner.save")}
                </button>
              )}
            </form>
          ) : (
            <p className="mt-1 px-3 py-2 text-gray-500">{t("hiddenResource")}</p>
          )}
        </div>
      </div>

      {detail && !readOnly && availableStatusActions(finding.status).length > 0 && (
        <div className="space-y-3 border-t pt-3">
          <div className="flex flex-wrap gap-2">
            {availableStatusActions(finding.status).map((status) => (
              <button
                key={status}
                type="button"
                disabled={busy}
                onClick={() => changeStatus(status)}
                className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50"
              >
                {t(`actions.${status}`)}
              </button>
            ))}
          </div>

          {pending?.kind === "snooze" && (
            <div className="flex flex-wrap items-end gap-2">
              <label className="text-sm">
                <span className="block font-medium text-gray-700">{t("snoozeFor")}</span>
                <select
                  className="mt-1 rounded-lg border border-gray-300 px-3 py-1.5"
                  value={snoozeDays}
                  onChange={(event) => setSnoozeDays(Number(event.target.value))}
                >
                  {SNOOZE_DAYS.map((days) => (
                    <option key={days} value={days}>
                      {t("snoozeDays", { count: days })}
                    </option>
                  ))}
                </select>
              </label>
              <PendingButtons
                busy={busy}
                onConfirm={() => changeStatus("snoozed")}
                onCancel={() => setPending(null)}
              />
            </div>
          )}

          {pending?.kind === "ignore" && (
            <div className="space-y-2">
              <label className="block text-sm">
                <span className="block font-medium text-gray-700">{t("ignoreReason")}</span>
                <textarea
                  className="mt-1 block w-full rounded-lg border border-gray-300 px-3 py-2"
                  rows={2}
                  maxLength={2000}
                  value={reason}
                  placeholder={t("ignoreReasonPlaceholder")}
                  onChange={(event) => setReason(event.target.value)}
                />
              </label>
              <PendingButtons
                busy={busy}
                onConfirm={() => changeStatus("ignored")}
                onCancel={() => setPending(null)}
              />
            </div>
          )}
        </div>
      )}

      {message && (
        <p
          role={message.tone === "error" ? "alert" : "status"}
          className={`text-sm ${message.tone === "error" ? "text-red-700" : "text-green-700"}`}
        >
          {message.text}
        </p>
      )}
    </article>
  );
}

function PendingButtons({
  busy,
  onConfirm,
  onCancel,
}: {
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("findings");
  return (
    <div className="flex gap-2">
      <button
        type="button"
        disabled={busy}
        onClick={onConfirm}
        className="rounded-lg bg-gray-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-gray-800 disabled:opacity-50"
      >
        {t("confirm")}
      </button>
      <button
        type="button"
        disabled={busy}
        onClick={onCancel}
        className="rounded-lg px-3 py-1.5 text-sm font-medium text-gray-600 hover:bg-gray-50"
      >
        {t("cancel")}
      </button>
    </div>
  );
}
