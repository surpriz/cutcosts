"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { HOME_PATH } from "@/lib/routes";
import { useTranslations } from "next-intl";
import { ArrowRight, CheckCircle, Clock, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import useSubscriptionStore from "@/stores/useSubscriptionStore";

const NEXT_STEPS = ["details", "act", "billing"] as const;

export default function PaymentSuccessContent() {
  const t = useTranslations("paymentSuccess");
  const router = useRouter();
  const { currentSubscription, fetchCurrentSubscription } = useSubscriptionStore();
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    // Give the Stripe webhook a moment to activate the plan, then read it back.
    const refresh = async () => {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      await fetchCurrentSubscription();
      setIsLoading(false);
    };
    refresh();
  }, [fetchCurrentSubscription]);

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gradient-to-b from-green-50 to-white">
        <Card className="w-full max-w-md">
          <CardContent className="pt-6 flex flex-col items-center gap-4">
            <Loader2 className="h-12 w-12 animate-spin text-green-600" />
            <p className="text-lg font-medium text-gray-700">{t("loading")}</p>
            <p className="text-sm text-gray-500 text-center">{t("loadingHint")}</p>
          </CardContent>
        </Card>
      </div>
    );
  }

  // Only say "active" when the API says so: the webhook may still be on its way.
  const plan = currentSubscription?.plan;
  const isActive = !!plan && Number(plan.price_monthly) > 0;
  const Icon = isActive ? CheckCircle : Clock;

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-b from-green-50 to-white p-4">
      <Card className="w-full max-w-md">
        <CardHeader className="text-center">
          <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-green-100">
            <Icon className="h-10 w-10 text-green-600" />
          </div>
          <CardTitle className="text-2xl">
            {isActive ? t("activeTitle") : t("pendingTitle")}
          </CardTitle>
          <CardDescription>
            {isActive ? t("activeBody", { plan: plan?.display_name ?? "" }) : t("pendingBody")}
          </CardDescription>
        </CardHeader>

        <CardContent className="space-y-2">
          <h3 className="font-semibold text-sm text-gray-900">{t("nextTitle")}</h3>
          <ul className="space-y-2 text-sm text-gray-600">
            {NEXT_STEPS.map((step) => (
              <li key={step} className="flex items-start gap-2">
                <ArrowRight className="h-4 w-4 mt-0.5 text-green-600 flex-shrink-0" />
                <span>{t(`next.${step}`)}</span>
              </li>
            ))}
          </ul>
        </CardContent>

        <CardFooter className="flex flex-col gap-2">
          <Button className="w-full" size="lg" onClick={() => router.push(HOME_PATH)}>
            {t("seeActions")}
          </Button>
          <Button
            variant="outline"
            className="w-full"
            onClick={() => router.push("/dashboard/subscription")}
          >
            {t("viewSubscription")}
          </Button>
        </CardFooter>
      </Card>
    </div>
  );
}
