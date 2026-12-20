import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { LandingNav } from "@/components/landing";
import { Footer } from "@/components/layout/Footer";
import { AWS_POLICY_ACTIONS } from "@/lib/awsPolicy";

/**
 * Public "Security and data" page (V0-03). Server-rendered so buyers,
 * search engines and agents read it without JavaScript. Permissions come
 * from the same constant as the connection screen.
 */
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("security.meta");
  return { title: t("title"), description: t("description") };
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border border-zinc-800 bg-zinc-900/40 p-6 md:p-8">
      <h2 className="mb-4 text-xl font-semibold text-zinc-50">{title}</h2>
      <div className="space-y-3 text-zinc-300">{children}</div>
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

export default async function SecurityPage() {
  const t = await getTranslations("security");

  return (
    <main className="flex min-h-screen flex-col bg-landing-deep">
      <LandingNav />
      <div className="mx-auto w-full max-w-4xl px-4 pb-24 pt-32 sm:px-6 lg:px-8">
        <h1 className="mb-4 text-4xl font-bold text-zinc-50">{t("title")}</h1>
        <p className="mb-12 text-lg text-zinc-400">{t("intro")}</p>

        <div className="space-y-8">
          <Section title={t("access.title")}>
            <p>{t("access.keys")}</p>
            <p>{t("access.role")}</p>
            <p>{t("access.revoke")}</p>
          </Section>

          <Section title={t("permissions.title")}>
            <p>{t("permissions.intro")}</p>
            <p className="font-medium text-zinc-50">{t("permissions.noWrite")}</p>
            <p className="font-medium text-zinc-50">{t("permissions.noContent")}</p>
            <p>{t("permissions.s3")}</p>
            <p>{t("permissions.lambda")}</p>
            <ul
              data-testid="aws-permissions"
              className="mt-4 grid grid-cols-1 gap-x-6 gap-y-1 rounded-xl bg-zinc-950/60 p-4 font-mono text-sm text-cyan-300 sm:grid-cols-2"
            >
              {AWS_POLICY_ACTIONS.map((action) => (
                <li key={action}>{action}</li>
              ))}
            </ul>
          </Section>

          <Section title={t("reads.title")}>
            <List items={[t("reads.item1"), t("reads.item2"), t("reads.item3")]} />
          </Section>

          <Section title={t("stored.title")}>
            <List
              items={[
                t("stored.item1"),
                t("stored.item2"),
                t("stored.item3"),
                t("stored.item4"),
                t("stored.item5"),
              ]}
            />
          </Section>

          <Section title={t("notStored.title")}>
            <List items={[t("notStored.item1"), t("notStored.item2"), t("notStored.item3")]} />
          </Section>

          <Section title={t("where.title")}>
            <p>{t("where.hosting")}</p>
            <p>{t("where.email")}</p>
            <p>
              {t("where.processors")}{" "}
              <Link href="/legal/privacy#data-sharing" className="text-cyan-400 hover:underline">
                {t("privacyLink")}
              </Link>
            </p>
          </Section>

          <Section title={t("retention.title")}>
            <List
              items={[
                t("retention.keys"),
                t("retention.scans"),
                t("retention.chat"),
                t("retention.ml"),
                t("retention.unverified"),
                t("retention.account"),
              ]}
            />
          </Section>

          <Section title={t("contact.title")}>
            <p>{t("contact.text")}</p>
          </Section>
        </div>
      </div>
      <Footer />
    </main>
  );
}
