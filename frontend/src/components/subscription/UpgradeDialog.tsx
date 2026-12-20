/**
 * Upgrade Dialog Component
 * Shows when user reaches a subscription limit
 */

"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import {
  AlertCircle,
  ArrowRight,
  Check,
  Crown,
  Lock,
  Sparkles,
  X,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/RadixDialog";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import useSubscriptionStore from "@/stores/useSubscriptionStore";
import { formatPlanPrice, isKnownPlan, sortPlans } from "@/lib/plans";

interface UpgradeDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  reason:
    | "scan_limit"
    | "cloud_account_limit"
    | "ai_chat"
    | "impact_tracking"
    | "api_access"
    | "email_notifications"
    | "waste_details";
  currentPlan?: "free" | "pro" | "enterprise";
}

const REASON_STYLE: Record<
  UpgradeDialogProps["reason"],
  { icon: typeof AlertCircle; iconColor: string }
> = {
  scan_limit: { icon: AlertCircle, iconColor: "text-orange-600" },
  cloud_account_limit: { icon: AlertCircle, iconColor: "text-orange-600" },
  ai_chat: { icon: Sparkles, iconColor: "text-blue-600" },
  impact_tracking: { icon: Sparkles, iconColor: "text-green-600" },
  api_access: { icon: Crown, iconColor: "text-purple-600" },
  email_notifications: { icon: Sparkles, iconColor: "text-blue-600" },
  waste_details: { icon: Lock, iconColor: "text-orange-600" },
};

export function UpgradeDialog({
  open,
  onOpenChange,
  reason,
  currentPlan = "free",
}: UpgradeDialogProps) {
  const router = useRouter();
  const locale = useLocale();
  const t = useTranslations("upgradeDialog");
  const tPricing = useTranslations("pricing");
  const { plans, fetchPlans } = useSubscriptionStore();

  // Prices come from the API, never from this component.
  useEffect(() => {
    if (open && plans.length === 0) fetchPlans();
  }, [open, plans.length, fetchPlans]);

  const style = REASON_STYLE[reason] ?? { icon: AlertCircle, iconColor: "text-orange-600" };
  const Icon = style.icon;
  const reasonKey = REASON_STYLE[reason] ? reason : "default";

  const recommendedName =
    reason === "api_access" || currentPlan !== "free" ? "enterprise" : "pro";
  const recommendedPlan = plans.find((plan) => plan.name === recommendedName);
  const recommendedLabel = recommendedPlan?.display_name ?? recommendedName;

  const features: string[] =
    reason === "cloud_account_limit" && plans.length > 0
      ? sortPlans(plans.filter((plan) => Number(plan.price_monthly) > 0)).map((plan) =>
          plan.max_cloud_accounts === null
            ? t("unlimitedAccountsOnPlan", { plan: plan.display_name })
            : t("accountsOnPlan", { plan: plan.display_name, count: plan.max_cloud_accounts })
        )
      : Object.values(t.raw(`reasons.${reasonKey}.features`) as Record<string, string>);

  const handleUpgrade = () => {
    onOpenChange(false);
    router.push("/pricing");
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <button
            onClick={() => onOpenChange(false)}
            className="absolute right-4 top-4 rounded-sm opacity-70 ring-offset-background transition-opacity hover:opacity-100 focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 disabled:pointer-events-none data-[state=open]:bg-accent data-[state=open]:text-muted-foreground"
          >
            <X className="h-4 w-4" />
            <span className="sr-only">{t("close")}</span>
          </button>
          <div className="flex items-center gap-3">
            <div
              className={`flex h-12 w-12 items-center justify-center rounded-full bg-opacity-10 ${
                style.iconColor.replace("text-", "bg-")
              }`}
            >
              <Icon className={`h-6 w-6 ${style.iconColor}`} />
            </div>
            <div>
              <DialogTitle>{t(`reasons.${reasonKey}.title`)}</DialogTitle>
              <DialogDescription className="text-left">
                {t(`reasons.${reasonKey}.description`)}
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <Separator />

        <div className="space-y-4">
          <div>
            <h4 className="font-semibold text-sm mb-3">
              {t("whatYouGet", { plan: recommendedLabel })}
            </h4>
            <ul className="space-y-2">
              {features.map((feature, idx) => (
                <li key={idx} className="flex items-start gap-2 text-sm">
                  <Check className="h-4 w-4 text-green-600 mt-0.5 flex-shrink-0" />
                  <span>{feature}</span>
                </li>
              ))}
            </ul>
          </div>

          {recommendedPlan && (
            <div className="rounded-lg bg-blue-50 p-4 border border-blue-200">
              <p className="text-sm text-blue-800">
                <strong>
                  {t("planPrice", {
                    plan: recommendedPlan.display_name,
                    price: formatPlanPrice(recommendedPlan, locale),
                  })}
                </strong>
                {isKnownPlan(recommendedPlan.name) && (
                  <> · {tPricing(`plans.${recommendedPlan.name}.description`)}</>
                )}
              </p>
            </div>
          )}
        </div>

        <DialogFooter className="flex-col sm:flex-col gap-2">
          <Button onClick={handleUpgrade} className="w-full" size="lg">
            <ArrowRight className="mr-2 h-4 w-4" />
            {t("viewPlans")}
          </Button>
          <Button
            variant="ghost"
            onClick={() => onOpenChange(false)}
            className="w-full"
          >
            {t("later")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
