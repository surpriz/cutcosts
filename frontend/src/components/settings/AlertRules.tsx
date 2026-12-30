"use client";

import { useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { APIError, notificationsAPI } from "@/lib/api";
import { defaultLocale, isLocale } from "@/i18n/config";
import { CHAT_NAMES } from "@/components/settings/ChatChannels";
import type { ChatChannel } from "@/types/chatChannels";
import type { AlertRule } from "@/types/notifications";

/** Refusals the server explains with a code. Anything else is a failure. */
const REFUSALS = [
  "invalid",
  "duplicate_rule",
  "address_declined",
  "too_many_rules",
  "daily_limit",
  "asked_recently",
  "not_pending",
  "plan_without_chat",
] as const;

const STATUS_STYLE = {
  active: "bg-green-100 text-green-900",
  pending: "bg-amber-100 text-amber-900",
  declined: "bg-gray-200 text-gray-900",
  broken: "bg-red-100 text-red-900",
} as const;

interface AlertRulesProps {
  rules: AlertRule[];
  knownOwners: string[];
  canEdit: boolean;
  canAdd: boolean;
  /** Connected Slack and Teams channels a rule may use. */
  channels: ChatChannel[];
  onChange: (rules: AlertRule[]) => void;
}

const EMAIL = "email";

/** Owner or team → email address, or chat channel. */
export function AlertRules({
  rules,
  knownOwners,
  canEdit,
  canAdd,
  channels,
  onChange,
}: AlertRulesProps) {
  const t = useTranslations("alerts");
  const locale = useLocale();
  const [match, setMatch] = useState("");
  const [address, setAddress] = useState("");
  const [chosen, setChosen] = useState(EMAIL);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const explain = (cause: unknown): string => {
    if (cause instanceof APIError) {
      const refusal = REFUSALS.find((code) => code === cause.message);
      if (refusal) return t(`errors.${refusal}`);
      if (cause.status === 422) return t("errors.invalid");
    }
    return t("saveError");
  };

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (cause) {
      setError(explain(cause));
    } finally {
      setBusy(false);
    }
  };

  const add = (event: React.FormEvent) => {
    event.preventDefault();
    void run(async () => {
      const created = await notificationsAPI.createRule({
        match,
        locale: isLocale(locale) ? locale : defaultLocale,
        ...(target === EMAIL ? { address } : { channel_id: target }),
      });
      onChange([...rules, created]);
      setMatch("");
      setAddress("");
    });
  };

  // The channel may have been disconnected since it was chosen.
  const target = channels.some((channel) => channel.id === chosen) ? chosen : EMAIL;
  const field = "mt-1 w-full rounded-lg border border-gray-400 px-3 py-2 text-gray-900";

  return (
    <section className="rounded-2xl bg-white p-6 shadow-lg md:p-8">
      <h2 className="text-xl font-bold text-gray-900">{t("rules.title")}</h2>
      <p className="mt-2 text-gray-700">{t("rules.intro")}</p>
      <p className="mt-2 text-sm text-gray-700">{t("rules.tags")}</p>

      {rules.length === 0 ? (
        <p className="mt-4 text-gray-700">{t("rules.empty")}</p>
      ) : (
        <ul className="mt-4 divide-y divide-gray-200">
          {rules.map((rule) => (
            <li key={rule.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
              <span className="min-w-0 basis-full break-words sm:flex-1 sm:basis-0 text-gray-900">
                <strong>{rule.match}</strong> → {rule.address}
                {rule.channel !== EMAIL && ` · ${CHAT_NAMES[rule.channel]}`}
              </span>
              <span
                className={`rounded-full px-3 py-1 text-sm font-medium ${STATUS_STYLE[rule.status]}`}
              >
                {t(`rules.status.${rule.status}`)}
              </span>
              {canAdd && rule.status === "pending" && (
                <button
                  type="button"
                  disabled={busy}
                  aria-label={t("rules.resendLabel", { address: rule.address })}
                  onClick={() =>
                    void run(async () => {
                      await notificationsAPI.resendConfirmation(rule.id);
                      setNotice(t("rules.resent", { address: rule.address }));
                    })
                  }
                  className="font-medium text-blue-700 hover:underline disabled:opacity-50"
                >
                  {t("rules.resend")}
                </button>
              )}
              {canEdit && (
                <button
                  type="button"
                  disabled={busy}
                  aria-label={t("rules.deleteLabel", {
                    match: rule.match,
                    address: rule.address,
                  })}
                  onClick={() =>
                    void run(async () => {
                      await notificationsAPI.deleteRule(rule.id);
                      onChange(rules.filter((other) => other.id !== rule.id));
                    })
                  }
                  className="font-medium text-red-700 hover:underline disabled:opacity-50"
                >
                  {t("rules.delete")}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      {canAdd && (
        <form onSubmit={add} className="mt-6 grid items-start gap-4 md:grid-cols-2">
          <div>
            <label htmlFor="rule-match" className="font-medium text-gray-900">
              {t("rules.match")}
            </label>
            <input
              id="rule-match"
              list="rule-owners"
              required
              maxLength={255}
              aria-describedby="rule-match-hint"
              value={match}
              onChange={(event) => setMatch(event.target.value)}
              className={field}
            />
            <datalist id="rule-owners">
              {knownOwners.map((owner) => (
                <option key={owner} value={owner} />
              ))}
            </datalist>
            <p id="rule-match-hint" className="mt-1 text-sm text-gray-700">
              {t("rules.matchHint")}
            </p>
          </div>
          <div>
            {channels.length > 0 && (
              <div className="mb-3">
                <label htmlFor="rule-target" className="font-medium text-gray-900">
                  {t("rules.target")}
                </label>
                <select
                  id="rule-target"
                  value={target}
                  onChange={(event) => setChosen(event.target.value)}
                  className={`${field} bg-white`}
                >
                  <option value={EMAIL}>{t("rules.address")}</option>
                  {channels.map((channel) => (
                    <option key={channel.id} value={channel.id}>
                      {channel.name} · {CHAT_NAMES[channel.service]}
                    </option>
                  ))}
                </select>
              </div>
            )}
            {target === EMAIL && (
              <>
                <label htmlFor="rule-address" className="font-medium text-gray-900">
                  {t("rules.address")}
                </label>
                <input
                  id="rule-address"
                  type="email"
                  required
                  value={address}
                  onChange={(event) => setAddress(event.target.value)}
                  className={field}
                />
              </>
            )}
          </div>
          {target === EMAIL && (
            <p className="text-sm text-gray-700 md:col-span-2">{t("rules.outside")}</p>
          )}
          <div className="md:col-span-2">
            <button
              type="submit"
              disabled={busy}
              className="rounded-lg bg-blue-600 px-5 py-2 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {t("rules.add")}
            </button>
          </div>
        </form>
      )}
      {!canEdit && <p className="mt-4 text-sm text-gray-700">{t("rules.readOnly")}</p>}
      {error && (
        <p role="alert" className="mt-4 text-sm font-medium text-red-700">
          {error}
        </p>
      )}
      <p role="status" className="mt-4 text-sm font-medium text-green-800 empty:hidden">
        {notice}
      </p>
    </section>
  );
}
