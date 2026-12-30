"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { APIError, authAPI } from "@/lib/api";

/** Opening the link changes nothing: only the click does, once signed in. */
export function ConfirmEmailChange({ token }: { token?: string }) {
  const t = useTranslations("emailChange");
  const [outcome, setOutcome] = useState<"idle" | "busy" | "done" | "badLink" | "failed">(
    token ? "idle" : "badLink"
  );

  const confirm = async () => {
    if (!token) return;
    setOutcome("busy");
    try {
      await authAPI.confirmEmailChange(token);
      setOutcome("done");
    } catch (cause) {
      setOutcome(cause instanceof APIError && cause.status === 400 ? "badLink" : "failed");
    }
  };

  return (
    <div className="rounded-2xl bg-white p-8 shadow-xl">
      <h1 className="text-2xl font-bold text-gray-900">{t("title")}</h1>
      {outcome === "done" ? (
        <p role="status" className="mt-4 text-gray-900">
          {t("done")}
        </p>
      ) : outcome === "badLink" ? (
        <p role="alert" className="mt-4 text-red-700">
          {t("badLink")}
        </p>
      ) : (
        <>
          <p className="mt-4 text-gray-700">{t("body")}</p>
          <button
            type="button"
            disabled={outcome === "busy"}
            onClick={() => void confirm()}
            className="mt-6 w-full rounded-lg bg-blue-600 px-5 py-3 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {t("button")}
          </button>
          {outcome === "failed" && (
            <p role="alert" className="mt-4 text-red-700">
              {t("failed")}
            </p>
          )}
        </>
      )}
    </div>
  );
}
