import type { Metadata } from "next";
import Link from "next/link";
import { getLocale, getTranslations } from "next-intl/server";
import { Check, Sparkles } from "lucide-react";
import { LandingNav } from "@/components/landing";
import { Footer } from "@/components/layout/Footer";
import { CurrentSubscriptionLoader, PlanAction } from "@/components/pricing/PlanAction";
import { getPublicPlans } from "@/lib/plans.server";
import { POPULAR_PLAN, formatPlanPrice, isKnownPlan, planFeatures, sortPlans } from "@/lib/plans";

// Locale comes from the request (cookie, Accept-Language): render per request.
// The plans themselves are cached for a few minutes in getPublicPlans.
export const dynamic = "force-dynamic";

const FAQ_ITEMS = ["freeScans", "freePlan", "changePlan", "payment", "cancel"] as const;

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("pricing");
  return {
    title: t("metaTitle"),
    description: t("metaDescription"),
    alternates: { canonical: "https://cutcosts.tech/pricing" },
  };
}

export default async function PricingPage() {
  const [t, tDemo, locale, plans] = await Promise.all([
    getTranslations("pricing"),
    getTranslations("demo"),
    getLocale(),
    getPublicPlans(),
  ]);

  return (
    <main className="flex min-h-screen flex-col bg-landing-deep text-zinc-50">
      <LandingNav />
      <CurrentSubscriptionLoader />

      <section className="relative overflow-hidden px-4 pb-20 pt-32 sm:px-6 md:pt-40 lg:px-8">
        <div className="absolute inset-0 bg-gradient-to-br from-cyan-500/5 via-transparent to-violet-500/5" />

        <div className="relative mx-auto max-w-7xl">
          <header className="mx-auto mb-16 max-w-3xl text-center">
            <h1 className="mb-6 text-4xl font-bold text-zinc-50 md:text-5xl">{t("title")}</h1>
            <p className="text-lg text-zinc-400 md:text-xl">{t("subtitle")}</p>
            <Link
              href="/demo"
              className="mt-8 inline-flex items-center rounded-lg border border-cyan-500/50 px-5 py-2.5 text-sm font-medium text-zinc-100 transition-colors hover:border-cyan-400 hover:bg-zinc-800/60"
            >
              {tDemo("open")}
            </Link>
          </header>

          {plans && plans.length > 0 ? (
            <>
              <div
                className={`mx-auto grid gap-8 ${
                  plans.length <= 2 ? "max-w-4xl md:grid-cols-2" : "max-w-6xl md:grid-cols-3"
                }`}
              >
                {sortPlans(plans).map((plan) => {
                  const highlighted = plan.name === POPULAR_PLAN;
                  const isFree = Number(plan.price_monthly) === 0;
                  const description = isKnownPlan(plan.name)
                    ? t(`plans.${plan.name}.description`)
                    : plan.description;

                  return (
                    <article
                      key={plan.id}
                      data-plan={plan.name}
                      className={`relative flex flex-col rounded-2xl p-8 backdrop-blur-sm ${
                        highlighted
                          ? "border-2 border-cyan-500/70 bg-zinc-900/80 shadow-2xl shadow-cyan-500/10 md:scale-105"
                          : "border border-zinc-800 bg-zinc-900/50"
                      }`}
                    >
                      {highlighted && (
                        <div className="absolute -top-4 left-1/2 flex -translate-x-1/2 items-center gap-1 whitespace-nowrap rounded-full bg-gradient-to-r from-cyan-500 to-violet-500 px-4 py-1 text-sm font-semibold text-zinc-950">
                          <Sparkles className="h-3 w-3" />
                          {t("mostPopular")}
                        </div>
                      )}

                      <h2 className="text-2xl font-bold text-zinc-50">{plan.display_name}</h2>
                      {description && <p className="mt-2 text-sm text-zinc-400">{description}</p>}

                      <p className="mt-6 flex items-baseline gap-2">
                        <span className="text-4xl font-bold text-zinc-50">
                          {formatPlanPrice(plan, locale)}
                        </span>
                        <span className="text-zinc-500">{t("perMonth")}</span>
                      </p>

                      <ul className="mt-8 flex-1 space-y-3">
                        {planFeatures(plan).map((feature) => (
                          <li key={feature.key} className="flex items-start gap-2">
                            <Check className="mt-0.5 h-5 w-5 flex-shrink-0 text-emerald-400" />
                            <span className="text-sm text-zinc-300">
                              {t(`features.${feature.key}`, feature.values)}
                            </span>
                          </li>
                        ))}
                      </ul>

                      <div className="mt-8">
                        <PlanAction planName={plan.name} isFree={isFree} highlighted={highlighted} />
                      </div>
                    </article>
                  );
                })}
              </div>
              <p className="mt-8 text-center text-sm text-zinc-500">{t("vatNote")}</p>
            </>
          ) : (
            <p
              role="status"
              className="mx-auto max-w-xl rounded-xl border border-zinc-800 bg-zinc-900/50 p-6 text-center text-zinc-400"
            >
              {t("unavailable")}
            </p>
          )}

          <div className="mx-auto mt-24 max-w-3xl">
            <h2 className="mb-8 text-center text-2xl font-bold text-zinc-50">{t("faq.title")}</h2>
            <dl className="space-y-6">
              {FAQ_ITEMS.map((item) => (
                <div key={item}>
                  <dt className="mb-2 font-semibold text-zinc-100">{t(`faq.items.${item}.q`)}</dt>
                  <dd className="text-zinc-400">{t(`faq.items.${item}.a`)}</dd>
                </div>
              ))}
            </dl>
          </div>

          <div className="mt-16 text-center">
            <p className="mb-4 text-zinc-400">{t("help")}</p>
            <Link
              href="/dashboard"
              className="inline-flex items-center rounded-lg border border-zinc-700 px-5 py-2.5 text-sm font-medium text-zinc-100 transition-colors hover:border-zinc-500 hover:bg-zinc-800/60"
            >
              {t("goToDashboard")}
            </Link>
          </div>
        </div>
      </section>

      <Footer />
    </main>
  );
}
