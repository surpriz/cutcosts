"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { HOME_PATH } from "@/lib/routes";
import { useTranslations } from "next-intl";
import { Loader2 } from "lucide-react";
import useSubscriptionStore from "@/stores/useSubscriptionStore";
import { useAuthStore } from "@/stores/useAuthStore";

interface PlanActionProps {
  planName: string;
  isFree: boolean;
  highlighted: boolean;
}

/**
 * The only interactive part of a pricing card. The price itself is rendered
 * on the server: this button can load later without hiding anything.
 */
export function PlanAction({ planName, isFree, highlighted }: PlanActionProps) {
  const t = useTranslations("pricing.cta");
  const router = useRouter();
  const { user } = useAuthStore();
  const { currentSubscription, createCheckoutSession } = useSubscriptionStore();
  const [isPending, setIsPending] = useState(false);

  const isCurrent = currentSubscription?.plan.name === planName;

  const handleClick = async () => {
    if (!user) {
      router.push("/auth/login?redirect=/pricing");
      return;
    }
    if (isFree) {
      router.push(HOME_PATH);
      return;
    }
    setIsPending(true);
    try {
      await createCheckoutSession(
        planName,
        `${window.location.origin}/payment/success`,
        `${window.location.origin}/pricing`
      );
    } catch {
      setIsPending(false);
    }
  };

  const base =
    "w-full inline-flex items-center justify-center gap-2 rounded-lg px-4 py-3 text-sm font-semibold transition-all duration-200 disabled:cursor-not-allowed disabled:opacity-60";
  const style = highlighted
    ? "bg-cyan-500 text-zinc-950 hover:bg-cyan-400 hover:shadow-lg hover:shadow-cyan-500/25"
    : "border border-zinc-700 text-zinc-100 hover:border-zinc-500 hover:bg-zinc-800/60";

  if (isCurrent) {
    return (
      <button type="button" className={`${base} border border-zinc-700 text-zinc-400`} disabled>
        {t("current")}
      </button>
    );
  }

  return (
    <button type="button" className={`${base} ${style}`} onClick={handleClick} disabled={isPending}>
      {isPending ? (
        <>
          <Loader2 className="h-4 w-4 animate-spin" />
          {t("processing")}
        </>
      ) : isFree ? (
        t("getStarted")
      ) : (
        t("subscribe")
      )}
    </button>
  );
}

/** Loads the signed-in user's subscription once, to mark the current plan. */
export function CurrentSubscriptionLoader() {
  const { user } = useAuthStore();
  const fetchCurrentSubscription = useSubscriptionStore((state) => state.fetchCurrentSubscription);

  useEffect(() => {
    if (user) fetchCurrentSubscription();
  }, [user, fetchCurrentSubscription]);

  return null;
}
