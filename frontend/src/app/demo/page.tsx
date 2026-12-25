import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { PriorityActions } from "@/components/findings/PriorityActions";
import { DemoNotice } from "@/components/layout/DemoBanner";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("demo");
  return {
    title: t("metaTitle"),
    description: t("metaDescription"),
    alternates: { canonical: "https://cutcosts.tech/demo" },
    // Made-up figures have no place in search results.
    robots: { index: false, follow: true },
  };
}

/** Public demo (V0-19): the paid view of the priority actions, on made-up data. */
export default async function DemoPage() {
  const t = await getTranslations("demo");

  return (
    <div className="min-h-screen bg-gray-50">
      <DemoNotice>
        <Link
          href="/auth/register"
          className="ml-2 rounded-lg bg-gray-900 px-3 py-1.5 font-semibold text-white hover:bg-gray-800"
        >
          {t("signUp")}
        </Link>
      </DemoNotice>
      <header className="border-b bg-white">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 md:px-6">
          <Link href="/" className="text-2xl font-bold text-gray-900">
            CutCosts
          </Link>
          <Link href="/pricing" className="text-sm font-medium text-gray-700 hover:text-gray-900">
            {t("pricing")}
          </Link>
        </div>
      </header>
      <main className="mx-auto max-w-6xl p-4 md:p-6">
        <PriorityActions demo />
      </main>
    </div>
  );
}
