import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { AlertLink } from "@/components/settings/AlertLink";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("alertLinks.confirm");
  return {
    title: t("metaTitle"),
    robots: { index: false, follow: false },
    // The address holds the token of the link.
    referrer: "no-referrer",
  };
}

export default function ConfirmAlertsPage({ searchParams }: { searchParams: { token?: string | string[] } }) {
  const { token } = searchParams;
  return <AlertLink kind="confirm" token={typeof token === "string" ? token : undefined} />;
}
