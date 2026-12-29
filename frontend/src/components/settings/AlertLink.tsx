"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { APIError, notificationsAPI } from "@/lib/api";

type Outcome = "idle" | "busy" | "done" | "doneAll" | "badLink" | "failed";

/**
 * Page behind a link of an alert email. Opening it changes nothing: mail
 * scanners open every link, only a click on the button counts.
 */
export function AlertLink({ kind, token }: { kind: "confirm" | "unsubscribe"; token?: string }) {
  const t = useTranslations("alertLinks");
  const [outcome, setOutcome] = useState<Outcome>(token ? "idle" : "badLink");

  const act = async (everything: boolean) => {
    if (!token) return;
    setOutcome("busy");
    try {
      if (kind === "confirm") await notificationsAPI.confirm(token);
      else await notificationsAPI.unsubscribe(token, everything);
      setOutcome(everything ? "doneAll" : "done");
    } catch (cause) {
      const refused = cause instanceof APIError && (cause.status === 400 || cause.status === 422);
      setOutcome(refused ? "badLink" : "failed");
    }
  };

  const finished = outcome === "done" || outcome === "doneAll";
  const doneText =
    kind === "confirm"
      ? t("confirm.done")
      : t(outcome === "doneAll" ? "unsubscribe.doneAll" : "unsubscribe.done");

  return (
    <main className="flex min-h-screen items-center justify-center bg-gray-100 p-4">
      <div className="w-full max-w-md rounded-2xl bg-white p-8 shadow-xl">
        <p className="text-lg font-bold text-gray-900">CutCosts</p>
        <h1 className="mt-4 text-2xl font-bold text-gray-900">{t(`${kind}.title`)}</h1>
        {finished ? (
          <p role="status" className="mt-4 text-gray-900">
            {doneText}
          </p>
        ) : outcome === "badLink" ? (
          <p role="alert" className="mt-4 text-red-700">
            {t("badLink")}
          </p>
        ) : (
          <>
            <p className="mt-4 text-gray-700">{t(`${kind}.body`)}</p>
            <div className="mt-6 flex flex-col gap-3">
              <button
                type="button"
                disabled={outcome === "busy"}
                onClick={() => void act(false)}
                className="rounded-lg bg-blue-600 px-5 py-3 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
              >
                {t(`${kind}.button`)}
              </button>
              {kind === "unsubscribe" && (
                <button
                  type="button"
                  disabled={outcome === "busy"}
                  onClick={() => void act(true)}
                  className="rounded-lg border border-gray-400 px-5 py-3 font-semibold text-gray-900 hover:bg-gray-50 disabled:opacity-50"
                >
                  {t("unsubscribe.all")}
                </button>
              )}
            </div>
            {outcome === "failed" && (
              <p role="alert" className="mt-4 text-red-700">
                {t("failed")}
              </p>
            )}
          </>
        )}
      </div>
    </main>
  );
}
