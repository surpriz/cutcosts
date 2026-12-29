import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { Unsubscribe } from "@/components/reports/Unsubscribe";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("reports.unsubscribe");
  // The address holds a signed token: keep it out of search and of other sites.
  return {
    title: t("metaTitle"),
    robots: { index: false, follow: false },
    referrer: "no-referrer",
  };
}

/** Public page behind the "stop receiving this report" link of the monthly email. */
export default function UnsubscribePage({
  searchParams,
}: {
  searchParams: { token?: string | string[] };
}) {
  const { token } = searchParams;
  return (
    <main className="flex min-h-screen items-center justify-center bg-gray-50 p-4">
      <div className="w-full max-w-md rounded-lg border bg-white p-6 md:p-8">
        <p className="mb-6 text-lg font-bold text-gray-900">CutCosts</p>
        <Unsubscribe token={typeof token === "string" ? token : ""} />
      </div>
    </main>
  );
}
