"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { APIError, serviceTokensAPI } from "@/lib/api";
import { apiDate } from "@/lib/dates";
import type { ServiceToken, ServiceTokens, TokenServiceName } from "@/types/serviceTokens";

/** Brand names: the same in every language. */
const SERVICE_NAMES: Record<TokenServiceName, string> = {
  slack: "Slack",
  teams: "Microsoft Teams",
  openai: "OpenAI",
  anthropic: "Anthropic",
  github: "GitHub",
};

/** Refusals the server explains with a code. Anything else is a failure. */
const REFUSALS = [
  "invalid_token",
  "already_connected",
  "service_closed",
  "vault_unavailable",
] as const;

type Open = { id: string; action: "replace" | "revoke" } | null;

interface TokenFieldProps {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
}

function TokenField({ id, label, value, onChange }: TokenFieldProps) {
  return (
    <div className="min-w-0 flex-1 basis-64">
      <label htmlFor={id} className="font-medium text-gray-900">
        {label}
      </label>
      <input
        id={id}
        type="password"
        required
        // A token is not a password: browsers must not offer to save it.
        autoComplete="new-password"
        spellCheck={false}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="mt-1 w-full rounded-lg border border-gray-400 px-3 py-2 text-gray-900"
      />
    </div>
  );
}

const PRIMARY =
  "rounded-lg bg-blue-600 px-5 py-2 font-semibold text-white hover:bg-blue-700 disabled:opacity-50";
const DANGER =
  "rounded-lg bg-red-700 px-5 py-2 font-semibold text-white hover:bg-red-800 disabled:opacity-50";
const QUIET = "font-medium text-blue-700 hover:underline disabled:opacity-50";

/**
 * Tokens of third-party services (rule 7.3): add, replace, revoke.
 * Shows nothing while no service accepts a token and none is stored, nor to
 * the members who may not manage them.
 */
export function ConnectedServices() {
  const t = useTranslations("connectedServices");
  const locale = useLocale();
  const [data, setData] = useState<ServiceTokens | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [open, setOpen] = useState<Open>(null);
  const [service, setService] = useState<TokenServiceName | "">("");
  const [added, setAdded] = useState("");
  const [replacement, setReplacement] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoadFailed(false);
    try {
      setData(await serviceTokensAPI.list());
    } catch (cause) {
      const notForThem = cause instanceof APIError && [403, 409].includes(cause.status);
      setLoadFailed(!notForThem);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (loadFailed) {
    return (
      <div role="alert" className="rounded-2xl bg-white p-8 shadow-lg">
        <p className="text-gray-900">{t("loadError")}</p>
        <button type="button" onClick={() => void load()} className={`mt-3 ${QUIET}`}>
          {t("retry")}
        </button>
      </div>
    );
  }
  if (!data || (data.services.length === 0 && data.tokens.length === 0)) return null;

  const free = data.services.filter((name) => !data.tokens.some((item) => item.service === name));
  const chosen = service && free.includes(service) ? service : free[0];

  const explain = (cause: unknown): string => {
    if (cause instanceof APIError) {
      const refusal = REFUSALS.find((code) => code === cause.message);
      if (refusal) return t(`errors.${refusal}`);
      if (cause.status === 422) return t("errors.invalid_token");
    }
    return t("errors.other");
  };

  const run = async (action: () => Promise<string>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await action());
      setOpen(null);
    } catch (cause) {
      setError(explain(cause));
    } finally {
      // Never kept in the page, whether it was accepted or not.
      setAdded("");
      setReplacement("");
      setBusy(false);
    }
  };

  const setTokens = (tokens: ServiceToken[]) => setData({ ...data, tokens });

  const add = (event: React.FormEvent) => {
    event.preventDefault();
    if (!chosen) return;
    void run(async () => {
      const created = await serviceTokensAPI.add(chosen, added);
      setTokens([...data.tokens, created]);
      return t("added", { service: SERVICE_NAMES[chosen] });
    });
  };

  const replace = (event: React.FormEvent, item: ServiceToken) => {
    event.preventDefault();
    void run(async () => {
      const updated = await serviceTokensAPI.replace(item.id, replacement);
      setTokens(data.tokens.map((other) => (other.id === item.id ? updated : other)));
      return t("replaced", { service: SERVICE_NAMES[item.service] });
    });
  };

  const revoke = (item: ServiceToken) =>
    void run(async () => {
      await serviceTokensAPI.revoke(item.id);
      setTokens(data.tokens.filter((other) => other.id !== item.id));
      return t("revoked", { service: SERVICE_NAMES[item.service] });
    });

  const toggle = (id: string, action: "replace" | "revoke") => {
    setReplacement("");
    setError(null);
    setNotice(null);
    setOpen(open?.id === id && open.action === action ? null : { id, action });
  };

  const day = (value: string) =>
    apiDate(value).toLocaleDateString(locale, { dateStyle: "medium" });

  return (
    <section className="rounded-2xl bg-white p-6 shadow-lg md:p-8">
      <h2 className="text-2xl font-bold text-gray-900">{t("title")}</h2>
      <p className="mt-2 text-gray-700">{t("intro")}</p>
      {!data.can_write && (
        <p className="mt-4 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-gray-900">
          {t("paidOnly")}{" "}
          <Link href="/pricing" className="font-semibold text-blue-700 hover:underline">
            {t("viewPlans")}
          </Link>
        </p>
      )}

      {data.tokens.length === 0 ? (
        <p className="mt-4 text-gray-700">{t("empty")}</p>
      ) : (
        <ul className="mt-4 divide-y divide-gray-200">
          {data.tokens.map((item) => {
            const name = SERVICE_NAMES[item.service];
            const opened = open?.id === item.id ? open.action : null;
            return (
              <li key={item.id} className="py-4">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                  <div className="min-w-0 flex-1 basis-56">
                    <p className="text-gray-900">
                      <strong>{name}</strong>{" "}
                      <span className="font-mono">
                        <span aria-hidden="true">•••• </span>
                        <span className="sr-only">{t("endsWith")} </span>
                        {item.last_four}
                      </span>
                    </p>
                    <p className="text-sm text-gray-700">
                      {item.rotated_at
                        ? t("replacedOn", { date: day(item.rotated_at) })
                        : t("addedOn", { date: day(item.created_at) })}
                      {" · "}
                      {item.last_used_at
                        ? t("usedOn", { date: day(item.last_used_at) })
                        : t("neverUsed")}
                    </p>
                  </div>
                  {data.can_write && (
                    <button
                      type="button"
                      disabled={busy}
                      aria-expanded={opened === "replace"}
                      aria-label={t("replaceLabel", { service: name })}
                      onClick={() => toggle(item.id, "replace")}
                      className={QUIET}
                    >
                      {t("replace")}
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={busy}
                    aria-expanded={opened === "revoke"}
                    aria-label={t("revokeLabel", { service: name })}
                    onClick={() => toggle(item.id, "revoke")}
                    className="font-medium text-red-700 hover:underline disabled:opacity-50"
                  >
                    {t("revoke")}
                  </button>
                </div>

                {opened === "replace" && (
                  <form
                    onSubmit={(event) => replace(event, item)}
                    className="mt-3 flex flex-wrap items-end gap-3"
                  >
                    <TokenField
                      id={`replace-${item.id}`}
                      label={t("newToken")}
                      value={replacement}
                      onChange={setReplacement}
                    />
                    <button type="submit" disabled={busy} className={PRIMARY}>
                      {t("save")}
                    </button>
                    <p className="basis-full text-sm text-gray-700">
                      {t("replaceHint", { service: name })}
                    </p>
                  </form>
                )}
                {opened === "revoke" && (
                  <div className="mt-3 rounded-lg border border-red-200 bg-red-50 p-4">
                    <p className="text-gray-900">{t("revokeWarning", { service: name })}</p>
                    <div className="mt-3 flex flex-wrap items-center gap-4">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => revoke(item)}
                        className={DANGER}
                      >
                        {t("confirmRevoke")}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setOpen(null)}
                        className={QUIET}
                      >
                        {t("cancel")}
                      </button>
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {data.can_write && chosen && (
        <form onSubmit={add} className="mt-6 flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor="token-service" className="font-medium text-gray-900">
              {t("service")}
            </label>
            <select
              id="token-service"
              value={chosen}
              onChange={(event) => setService(event.target.value as TokenServiceName)}
              className="mt-1 block rounded-lg border border-gray-400 bg-white px-3 py-2 text-gray-900"
            >
              {free.map((name) => (
                <option key={name} value={name}>
                  {SERVICE_NAMES[name]}
                </option>
              ))}
            </select>
          </div>
          <TokenField id="token-value" label={t("token")} value={added} onChange={setAdded} />
          <button type="submit" disabled={busy} className={PRIMARY}>
            {t("add")}
          </button>
        </form>
      )}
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
