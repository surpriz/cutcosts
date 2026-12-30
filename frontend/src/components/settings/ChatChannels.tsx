"use client";

import { useState } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { chatErrorKey } from "@/components/settings/chatErrors";
import { defaultLocale, isLocale, locales, type Locale } from "@/i18n/config";
import { chatChannelsAPI } from "@/lib/api";
import type { ChatChannel, ChatChannels as Data, ChatServiceName } from "@/types/chatChannels";
import { ALERT_KINDS, type AlertPreferences } from "@/types/notifications";

/** Brand names: the same in every language. */
export const CHAT_NAMES: Record<ChatServiceName, string> = {
  slack: "Slack",
  teams: "Microsoft Teams",
};
const LANGUAGE_NAMES: Record<Locale, string> = { en: "English", fr: "Français" };

const PRIMARY =
  "rounded-lg bg-blue-600 px-5 py-2 font-semibold text-white hover:bg-blue-700 disabled:opacity-50";
const DANGER =
  "rounded-lg bg-red-700 px-5 py-2 font-semibold text-white hover:bg-red-800 disabled:opacity-50";
const QUIET = "font-medium text-blue-700 hover:underline disabled:opacity-50";
const FIELD = "mt-1 w-full rounded-lg border border-gray-400 px-3 py-2 text-gray-900";

interface ChatChannelsProps {
  data: Data;
  onChange: (channels: ChatChannel[]) => void;
  /** A channel goes away with its rules. */
  onDisconnected: () => void;
}

/**
 * Slack and Teams channels (V1-04): connect, test, choose what they get,
 * disconnect. Shows nothing while no service is open and none is connected.
 */
export function ChatChannels({ data, onChange, onDisconnected }: ChatChannelsProps) {
  const t = useTranslations("chatChannels");
  const tAlerts = useTranslations("alerts");
  const pageLocale = useLocale();
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [leaving, setLeaving] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  if (data.services.length === 0 && data.channels.length === 0) return null;
  const canConnect = data.available && data.can_edit;

  const run = async (action: () => Promise<string | null>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await action());
    } catch (cause) {
      setError(t(chatErrorKey(cause)));
    } finally {
      setBusy(false);
    }
  };

  const put = (updated: ChatChannel) =>
    onChange(data.channels.map((other) => (other.id === updated.id ? updated : other)));

  const connectSlack = () =>
    void run(async () => {
      const { url: slackPage } = await chatChannelsAPI.startSlack();
      window.location.assign(slackPage);
      return null;
    });

  const connectTeams = (event: React.FormEvent) => {
    event.preventDefault();
    void run(async () => {
      try {
        const created = await chatChannelsAPI.connectTeams({
          name,
          url,
          locale: isLocale(pageLocale) ? pageLocale : defaultLocale,
        });
        onChange([...data.channels, created]);
        setName("");
        return t("teams.connected", { name: created.name });
      } finally {
        // Never kept in the page, whether it was accepted or not.
        setUrl("");
      }
    });
  };

  const test = (channel: ChatChannel) =>
    void run(async () => {
      try {
        await chatChannelsAPI.test(channel.id);
        put({ ...channel, status: "connected" });
        return t(`tested.${channel.service}`, { name: channel.name });
      } catch (cause) {
        if (chatErrorKey(cause) === "errors.channel_gone") put({ ...channel, status: "broken" });
        throw cause;
      }
    });

  const change = (channel: ChatChannel, changes: Partial<AlertPreferences>) =>
    void run(async () => {
      put(await chatChannelsAPI.update(channel.id, changes));
      return null;
    });

  const disconnect = (channel: ChatChannel) =>
    void run(async () => {
      const { revoked } = await chatChannelsAPI.disconnect(channel.id);
      const left = data.channels.filter((other) => other.id !== channel.id);
      setLeaving(null);
      onChange(left);
      onDisconnected();
      if (channel.service === "teams") return t("gone.teams", { name: channel.name });
      if (revoked) return t("gone.slackRevoked");
      const shared = left.some(
        (other) => other.service === "slack" && other.workspace_name === channel.workspace_name
      );
      return t(shared ? "gone.slackShared" : "gone.slackUnconfirmed", { name: channel.name });
    });

  return (
    <section className="rounded-2xl bg-white p-6 shadow-lg md:p-8">
      <h2 className="text-xl font-bold text-gray-900">{t("title")}</h2>
      <p className="mt-2 text-gray-700">{t("intro")}</p>
      <p className="mt-2 text-sm text-gray-700">{t("content")}</p>
      {!data.available && (
        <p className="mt-4 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-gray-900">
          {t("notInPlan")}{" "}
          <Link href="/pricing" className="font-semibold text-blue-700 hover:underline">
            {t("viewPlans")}
          </Link>
        </p>
      )}

      {data.channels.length > 0 && (
        <ul className="mt-4 divide-y divide-gray-200">
          {data.channels.map((channel) => (
            <li key={channel.id} className="py-4">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <p className="min-w-0 basis-full break-words text-gray-900 sm:flex-1 sm:basis-0">
                  <strong>{channel.name}</strong>
                  <span className="text-gray-700">
                    {" · "}
                    {CHAT_NAMES[channel.service]}
                    {channel.workspace_name && ` · ${channel.workspace_name}`}
                  </span>
                </p>
                <span
                  className={`rounded-full px-3 py-1 text-sm font-medium ${
                    channel.status === "connected"
                      ? "bg-green-100 text-green-900"
                      : "bg-red-100 text-red-900"
                  }`}
                >
                  {t(`status.${channel.status}`)}
                </span>
                {canConnect && (
                  <button
                    type="button"
                    disabled={busy}
                    aria-label={t("testLabel", { name: channel.name })}
                    onClick={() => test(channel)}
                    className={QUIET}
                  >
                    {t("test")}
                  </button>
                )}
                {data.can_edit && (
                  <button
                    type="button"
                    disabled={busy}
                    aria-expanded={leaving === channel.id}
                    aria-label={t("disconnectLabel", { name: channel.name })}
                    onClick={() => setLeaving(leaving === channel.id ? null : channel.id)}
                    className="font-medium text-red-700 hover:underline disabled:opacity-50"
                  >
                    {t("disconnect")}
                  </button>
                )}
              </div>
              {channel.status === "broken" && (
                <p className="mt-2 text-sm text-gray-900">{t("brokenHint")}</p>
              )}

              <fieldset
                disabled={busy || !data.can_edit}
                className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-gray-900"
              >
                <legend className="sr-only">{t("receives", { name: channel.name })}</legend>
                {ALERT_KINDS.map((kind) => (
                  <label key={kind} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      className="h-4 w-4 accent-blue-600"
                      checked={channel.preferences[kind]}
                      onChange={(event) => change(channel, { [kind]: event.target.checked })}
                    />
                    {tAlerts(`mine.${kind}`)}
                  </label>
                ))}
                <label className="flex items-center gap-2">
                  {t("language")}
                  <select
                    value={channel.preferences.locale}
                    onChange={(event) => {
                      const locale = event.target.value;
                      if (isLocale(locale)) change(channel, { locale });
                    }}
                    className="rounded-lg border border-gray-400 bg-white px-2 py-1"
                  >
                    {locales.map((locale) => (
                      <option key={locale} value={locale}>
                        {LANGUAGE_NAMES[locale]}
                      </option>
                    ))}
                  </select>
                </label>
              </fieldset>

              {leaving === channel.id && (
                <div className="mt-3 rounded-lg border border-red-200 bg-red-50 p-4">
                  <p className="text-gray-900">{t(`disconnectWarning.${channel.service}`)}</p>
                  <div className="mt-3 flex flex-wrap items-center gap-4">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => disconnect(channel)}
                      className={DANGER}
                    >
                      {t("confirmDisconnect")}
                    </button>
                    <button type="button" onClick={() => setLeaving(null)} className={QUIET}>
                      {t("cancel")}
                    </button>
                  </div>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {canConnect && data.services.includes("slack") && (
        <div className="mt-6 border-t border-gray-200 pt-6">
          <h3 className="font-semibold text-gray-900">Slack</h3>
          <p className="mt-1 text-sm text-gray-700">{t("slack.hint")}</p>
          <button
            type="button"
            disabled={busy}
            onClick={connectSlack}
            className={`mt-3 ${PRIMARY}`}
          >
            {t("slack.connect")}
          </button>
        </div>
      )}

      {canConnect && data.services.includes("teams") && (
        <form onSubmit={connectTeams} className="mt-6 border-t border-gray-200 pt-6">
          <h3 className="font-semibold text-gray-900">Microsoft Teams</h3>
          <ol className="mt-1 list-decimal space-y-1 pl-5 text-sm text-gray-700">
            <li>{t("teams.step1")}</li>
            <li>{t("teams.step2")}</li>
            <li>{t("teams.step3")}</li>
          </ol>
          <div className="mt-4 grid items-start gap-4 md:grid-cols-2">
            <div>
              <label htmlFor="teams-name" className="font-medium text-gray-900">
                {t("teams.name")}
              </label>
              <input
                id="teams-name"
                required
                maxLength={100}
                value={name}
                onChange={(event) => setName(event.target.value)}
                className={FIELD}
              />
            </div>
            <div>
              <label htmlFor="teams-url" className="font-medium text-gray-900">
                {t("teams.url")}
              </label>
              <input
                id="teams-url"
                type="password"
                required
                // A secret, but not a password: browsers must not offer to save it.
                autoComplete="new-password"
                spellCheck={false}
                aria-describedby="teams-url-hint"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                className={FIELD}
              />
              <p id="teams-url-hint" className="mt-1 text-sm text-gray-700">
                {t("teams.urlHint")}
              </p>
            </div>
          </div>
          <button type="submit" disabled={busy} className={`mt-4 ${PRIMARY}`}>
            {t("teams.connect")}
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
