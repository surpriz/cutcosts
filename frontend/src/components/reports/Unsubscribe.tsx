"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { reportsAPI } from "@/lib/api";

/** Turns the monthly email off as soon as the link is opened: one click, no sign-in. */
export function Unsubscribe({ token }: { token: string }) {
  const t = useTranslations("reports.unsubscribe");
  const [state, setState] = useState<"working" | "done" | "failed">("working");
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    reportsAPI
      .unsubscribe(token)
      .then(() => setState("done"))
      .catch(() => setState("failed"));
  }, [token]);

  return (
    <div role="status">
      <h1 className="text-2xl font-bold text-gray-900">{t(`${state}.title`)}</h1>
      <p className="mt-3 text-gray-700">{t(`${state}.body`)}</p>
      {state !== "working" && (
        <Link
          href="/dashboard/reports"
          className="mt-6 inline-block font-semibold text-blue-700 underline"
        >
          {t("settings")}
        </Link>
      )}
    </div>
  );
}
