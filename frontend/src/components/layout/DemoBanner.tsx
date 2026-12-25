"use client";

import { useEffect, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { FlaskConical } from "lucide-react";
import { useAuthStore } from "@/stores/useAuthStore";

/** The notice itself, for any screen that shows demo data. */
export function DemoNotice({ children }: { children?: ReactNode }) {
  const t = useTranslations("demoBanner");

  return (
    <div
      role="status"
      className="sticky top-0 z-40 flex flex-wrap items-center justify-center gap-x-2 gap-y-1 border-b border-amber-300 bg-amber-100 px-4 py-2 text-center text-sm text-amber-950"
    >
      <FlaskConical className="h-4 w-4" aria-hidden="true" />
      <strong>{t("title")}</strong>
      <span>{t("body")}</span>
      {children}
    </div>
  );
}

/**
 * Says that every figure on screen is made up (V0-16). Shown on each screen of
 * a demo organization, and cannot be dismissed.
 */
export function DemoBanner() {
  const user = useAuthStore((state) => state.user);
  const fetchCurrentUser = useAuthStore((state) => state.fetchCurrentUser);

  // Some screens never load the user themselves.
  useEffect(() => {
    if (!user) void fetchCurrentUser();
  }, [user, fetchCurrentUser]);

  if (!user?.is_demo) return null;

  return <DemoNotice />;
}
