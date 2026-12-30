import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";
import { LandingNav } from "@/components/landing";
import { Footer } from "@/components/layout/Footer";
import {
  AWS_ROLE,
  AZURE_ROLE,
  HOSTING,
  LEGACY_KEYS_IN_USE,
  REPORT_RETENTION_MONTHS,
  RETENTION_DAYS_AFTER_DELETION,
  awsActionsByService,
} from "@/lib/security/facts";
import { azureExclusions } from "@/lib/security/azure-transparency";
import { isProviderEnabled } from "@/lib/providers";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("security");
  return {
    title: t("metaTitle"),
    description: t("metaDescription"),
    alternates: { canonical: "https://cutcosts.tech/security" },
  };
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-4">
      <h2 className="text-xl font-semibold text-zinc-50">{title}</h2>
      {children}
    </section>
  );
}

function List({ items }: { items: string[] }) {
  return (
    <ul className="list-disc space-y-2 pl-5">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

function ActionTable({
  rows,
  service,
  actions,
}: {
  rows: [string, string[]][];
  service: string;
  actions: string;
}) {
  return (
    <div className="overflow-x-auto rounded-lg border border-zinc-800">
      <table className="w-full text-left text-sm">
        <thead className="bg-zinc-900 text-zinc-300">
          <tr>
            <th scope="col" className="px-4 py-2 font-medium">{service}</th>
            <th scope="col" className="px-4 py-2 font-medium">{actions}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([name, list]) => (
            <tr key={name} className="border-t border-zinc-800 align-top">
              <td className="px-4 py-2 font-mono text-zinc-200">{name}</td>
              <td className="px-4 py-2">
                <ul className="space-y-1 font-mono text-xs">
                  {list.map((action) => (
                    <li key={action}>{action}</li>
                  ))}
                </ul>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default async function SecurityPage() {
  const t = await getTranslations("security");
  const tAzure = await getTranslations("azureTransparency");
  const azure = isProviderEnabled("azure");
  const locale = await getLocale();
  const country = new Intl.DisplayNames([locale], { type: "region" }).of(HOSTING.countryCode);

  return (
    <main className="flex min-h-screen flex-col bg-landing-deep">
      <LandingNav />
      <article className="mx-auto w-full max-w-3xl space-y-12 px-4 pb-20 pt-32 text-zinc-400 sm:px-6">
        <header className="space-y-4">
          <h1 className="text-3xl font-bold text-zinc-50 sm:text-4xl">{t("title")}</h1>
          <p className="text-lg">{t("intro")}</p>
          <p className="text-sm text-zinc-500">{t("lastUpdated")}</p>
        </header>

        <Section title={t("connection.title")}>
          {LEGACY_KEYS_IN_USE && (
            <>
              <p>{t(azure ? "connection.currentAzure" : "connection.current")}</p>
              <p>{t(azure ? "connection.storedAzure" : "connection.stored")}</p>
              <p>{t(azure ? "connection.frozenAzure" : "connection.frozen")}</p>
            </>
          )}
          <p>{t(azure ? "connection.revokeAzure" : "connection.revoke")}</p>
        </Section>

        <Section title={t(azure ? "permissions.titleAzure" : "permissions.title")}>
          <p>{t("permissions.intro")}</p>

          <h3 className="font-medium text-zinc-200">{t("permissions.managedTitle")}</h3>
          <ul className="list-disc space-y-1 pl-5 font-mono text-sm text-zinc-200">
            {AWS_ROLE.managedPolicies.map((name) => (
              <li key={name}>{name}</li>
            ))}
          </ul>
          <p>{t("permissions.managedBody")}</p>

          <h3 className="font-medium text-zinc-200">{t("permissions.addedTitle")}</h3>
          <ActionTable
            rows={awsActionsByService(AWS_ROLE.allow)}
            service={t("permissions.service")}
            actions={t("permissions.actions")}
          />

          <h3 className="font-medium text-zinc-200">{t("permissions.deniedTitle")}</h3>
          <p>{t("permissions.deniedBody")}</p>
          <ActionTable
            rows={awsActionsByService(AWS_ROLE.deny)}
            service={t("permissions.service")}
            actions={t("permissions.actions")}
          />

          <p>{t("permissions.configValues")}</p>
          {LEGACY_KEYS_IN_USE && <p>{t("permissions.olderPolicy")}</p>}
          {azure ? (
            <>
              <h3 className="font-medium text-zinc-200">{t("permissions.azureTitle")}</h3>
              <p>{t("permissions.azureIntro")}</p>
              <p className="font-mono text-sm text-zinc-200">{AZURE_ROLE.actions.join(", ")}</p>
              <ActionTable
                rows={azureExclusions().map(([category, list]): [string, string[]] => [
                  tAzure(`never.${category}.title`),
                  list,
                ])}
                service={t("permissions.azureExcluded")}
                actions={t("permissions.actions")}
              />
              <p>{t("permissions.configValuesAzure")}</p>
              <p>{t("permissions.otherProvidersOpen")}</p>
            </>
          ) : (
            <p>{t("permissions.otherProviders")}</p>
          )}
        </Section>

        <Section title={t("hosting.title")}>
          <p>{t("hosting.body", { ...HOSTING, country: country ?? HOSTING.countryCode })}</p>
          <h3 className="font-medium text-zinc-200">{t("hosting.thirdPartiesTitle")}</h3>
          <List
            items={[
              t("hosting.anthropic"),
              t("hosting.stripe"),
              t("hosting.ses"),
              t("hosting.chat"),
              t("hosting.sentry"),
              t("hosting.google"),
            ]}
          />
        </Section>

        <Section title={t("stored.title")}>
          <List
            items={[
              t("stored.account"),
              t("stored.cloudAccounts"),
              t("stored.resources"),
              t("stored.findings"),
              t("stored.chat"),
              t("stored.cloudBill"),
              t("stored.reports"),
              t("stored.billing"),
              t("stored.alerts"),
              t("stored.chatChannels"),
            ]}
          />
        </Section>

        <Section title={t("notStored.title")}>
          <List
            items={[
              t("notStored.objects"),
              t("notStored.databases"),
              t("notStored.code"),
              t("notStored.logs"),
              t("notStored.cards"),
            ]}
          />
        </Section>

        <Section title={t("retention.title")}>
          <p>{t("retention.active")}</p>
          <p>{t("retention.reports", { months: REPORT_RETENTION_MONTHS })}</p>
          <p>{t("retention.cloudAccount")}</p>
          <p>{t("retention.account", { days: RETENTION_DAYS_AFTER_DELETION })}</p>
          <p>{t("retention.anonymized")}</p>
        </Section>
      </article>
      <Footer />
    </main>
  );
}
