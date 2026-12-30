"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { chatErrorKey } from "@/components/settings/chatErrors";
import { defaultLocale, isLocale } from "@/i18n/config";
import { chatChannelsAPI } from "@/lib/api";

type Result = { tone: "ok" | "error"; text: string } | null;

/** Where Slack sends the user back, after they accepted or refused. */
export function SlackReturn() {
  const t = useTranslations("chatChannels");
  const locale = useLocale();
  const [result, setResult] = useState<Result>(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return; // The code of Slack works once.
    started.current = true;
    const query = new URLSearchParams(window.location.search);
    const code = query.get("code");
    const state = query.get("state");
    window.history.replaceState({}, "", window.location.pathname);
    if (!code || !state) {
      setResult({ tone: "error", text: t("slack.cancelled") });
      return;
    }
    chatChannelsAPI
      .finishSlack(code, state, isLocale(locale) ? locale : defaultLocale)
      .then((channel) =>
        setResult({ tone: "ok", text: t("slack.connected", { name: channel.name }) })
      )
      .catch((cause: unknown) => setResult({ tone: "error", text: t(chatErrorKey(cause)) }));
  }, [t, locale]);

  return (
    <main className="mx-auto max-w-xl p-6">
      <section className="rounded-2xl bg-white p-8 shadow-lg">
        <h1 className="text-2xl font-bold text-gray-900">{t("slack.returnTitle")}</h1>
        {result ? (
          <p role={result.tone === "error" ? "alert" : "status"} className="mt-4 text-gray-900">
            {result.text}
          </p>
        ) : (
          <p role="status" className="mt-4 text-gray-700">
            {t("slack.finishing")}
          </p>
        )}
        <Link
          href="/dashboard/settings?tab=notifications"
          className="mt-6 inline-block font-semibold text-blue-700 hover:underline"
        >
          {t("slack.back")}
        </Link>
      </section>
    </main>
  );
}
