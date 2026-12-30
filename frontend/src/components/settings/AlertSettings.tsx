"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { ChatChannels } from "@/components/settings/ChatChannels";
import { AlertRules } from "@/components/settings/AlertRules";
import { authAPI, chatChannelsAPI, notificationsAPI } from "@/lib/api";
import type { ChatChannels as ChatChannelsData } from "@/types/chatChannels";
import { isLocale, locales } from "@/i18n/config";
import {
  ALERT_KINDS,
  type AlertPreferences,
  type NotificationSettings,
} from "@/types/notifications";

const LANGUAGE_NAMES = { en: "English", fr: "Français" } as const;

interface SwitchProps {
  id: string;
  label: string;
  hint: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}

function Switch({ id, label, hint, checked, onChange }: SwitchProps) {
  return (
    <div className="flex items-center justify-between gap-4 border-b border-gray-200 py-4">
      <div>
        <label htmlFor={id} className="font-semibold text-gray-900">
          {label}
        </label>
        <p id={`${id}-hint`} className="text-sm text-gray-700">
          {hint}
        </p>
      </div>
      <input
        id={id}
        type="checkbox"
        role="switch"
        aria-describedby={`${id}-hint`}
        className="h-5 w-5 shrink-0 cursor-pointer accent-blue-600"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
    </div>
  );
}

/** Alerts by email (V1-04): what I receive, and who gets the alerts of whom. */
export function AlertSettings() {
  const t = useTranslations("alerts");
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  const [chat, setChat] = useState<ChatChannelsData | null>(null);
  const [scanEmails, setScanEmails] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);

  const load = useCallback(async () => {
    setLoadFailed(false);
    try {
      const [loaded, channels, user] = await Promise.all([
        notificationsAPI.settings(),
        chatChannelsAPI.list(),
        authAPI.getCurrentUser(),
      ]);
      setSettings(loaded);
      setChat(channels);
      setScanEmails(user.email_scan_notifications ?? true);
    } catch {
      setLoadFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (loadFailed) {
    return (
      <div role="alert" className="rounded-2xl bg-white p-8 shadow-lg">
        <p className="text-gray-900">{t("loadError")}</p>
        <button
          type="button"
          onClick={() => void load()}
          className="mt-3 font-semibold text-blue-700 hover:underline"
        >
          {t("retry")}
        </button>
      </div>
    );
  }
  if (!settings) {
    return <div aria-busy="true" className="h-64 animate-pulse rounded-2xl bg-white shadow-lg" />;
  }

  // Shown at once, put back if the server refuses.
  const change = async (changes: Partial<AlertPreferences>) => {
    const before = settings.preferences;
    const show = (preferences: AlertPreferences) =>
      setSettings((current) => current && { ...current, preferences });
    setSaveFailed(false);
    show({ ...before, ...changes });
    try {
      show(await notificationsAPI.updatePreferences(changes));
    } catch {
      show(before);
      setSaveFailed(true);
    }
  };

  const changeScanEmails = async (enabled: boolean) => {
    setSaveFailed(false);
    setScanEmails(enabled);
    try {
      await authAPI.setScanEmails(enabled);
    } catch {
      setScanEmails(!enabled);
      setSaveFailed(true);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl bg-white p-6 shadow-lg md:p-8">
        <h2 className="text-2xl font-bold text-gray-900">{t("title")}</h2>
        <p className="mt-2 text-gray-700">{t("intro")}</p>
        {!settings.available && (
          <p className="mt-4 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-gray-900">
            {t("paidOnly")}{" "}
            <Link href="/pricing" className="font-semibold text-blue-700 hover:underline">
              {t("viewPlans")}
            </Link>
          </p>
        )}

        <h3 className="mt-6 text-lg font-semibold text-gray-900">{t("mine.title")}</h3>
        <Switch
          id="alert-scan"
          label={t("mine.scan")}
          hint={t("mine.scanHint")}
          checked={scanEmails}
          onChange={(checked) => void changeScanEmails(checked)}
        />
        {ALERT_KINDS.map((kind) => (
          <Switch
            key={kind}
            id={`alert-${kind}`}
            label={t(`mine.${kind}`)}
            hint={t(`mine.${kind}Hint`)}
            checked={settings.preferences[kind]}
            onChange={(checked) => void change({ [kind]: checked })}
          />
        ))}
        <div className="flex items-center justify-between gap-4 pt-4">
          <label htmlFor="alert-locale" className="font-semibold text-gray-900">
            {t("mine.locale")}
          </label>
          <select
            id="alert-locale"
            value={settings.preferences.locale}
            onChange={(event) => {
              const locale = event.target.value;
              if (isLocale(locale)) void change({ locale });
            }}
            className="rounded-lg border border-gray-400 bg-white px-3 py-2 text-gray-900"
          >
            {locales.map((locale) => (
              <option key={locale} value={locale}>
                {LANGUAGE_NAMES[locale]}
              </option>
            ))}
          </select>
        </div>
        {saveFailed && (
          <p role="alert" className="mt-4 text-sm font-medium text-red-700">
            {t("saveError")}
          </p>
        )}
      </section>

      {chat && (
        <ChatChannels
          data={chat}
          onChange={(channels) => setChat((current) => current && { ...current, channels })}
          onDisconnected={() => void load()}
        />
      )}

      <AlertRules
        channels={chat?.available ? chat.channels : []}
        rules={settings.rules}
        knownOwners={settings.known_owners}
        canEdit={settings.can_edit_rules}
        canAdd={settings.can_edit_rules && settings.available}
        onChange={(rules) => setSettings((current) => current && { ...current, rules })}
      />
    </div>
  );
}
