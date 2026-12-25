import Link from "next/link";
import { useTranslations } from "next-intl";
import { HOME_PATH } from "@/lib/routes";

/** On screens listing raw detections: their amounts are hints, not savings. */
export function EstimateNotice() {
  const t = useTranslations("savingsNotice");
  return (
    <p className="rounded-lg border border-blue-200 bg-blue-50 p-4 text-sm text-blue-900">
      {t("estimates")}{" "}
      <Link href={HOME_PATH} className="font-semibold underline">
        {t("link")}
      </Link>
    </p>
  );
}
