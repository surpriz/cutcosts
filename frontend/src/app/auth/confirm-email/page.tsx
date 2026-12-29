import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { ConfirmEmailChange } from "@/components/auth/ConfirmEmailChange";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("emailChange");
  return {
    title: t("metaTitle"),
    robots: { index: false, follow: false },
    // The address of the page holds the token of the link.
    referrer: "no-referrer",
  };
}

export default function Page({ searchParams }: { searchParams: { token?: string | string[] } }) {
  const { token } = searchParams;
  return <ConfirmEmailChange token={typeof token === "string" ? token : undefined} />;
}
