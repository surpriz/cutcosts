import Link from "next/link";
import { useTranslations } from "next-intl";
import { CheckCircle } from "lucide-react";

/**
 * A scan that found no waste. It says nothing about security: flaws are in the
 * priority actions, so never claim here that the account is clean.
 */
export function NoWasteNotice() {
  const t = useTranslations("noWaste");
  return (
    <div className="mt-4 rounded-lg border border-gray-200 bg-gray-50 p-3 text-sm text-gray-700">
      <div className="flex items-center gap-2">
        <CheckCircle className="h-4 w-4 text-green-600" />
        <span className="font-semibold">{t("title")}</span>
      </div>
      <p className="ml-6 mt-1">
        {t("body")}{" "}
        <Link href="/dashboard/findings" className="font-semibold underline">
          {t("link")}
        </Link>
      </p>
    </div>
  );
}
