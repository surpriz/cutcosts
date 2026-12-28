import { useTranslations } from "next-intl";

/** Name of a kind of resource. A new kind without a translation stays readable. */
export function useResourceTypeName(): (type: string) => string {
  const t = useTranslations("resourceTypes");
  return (type) => (t.has(type as never) ? t(type as never) : type.replace(/_/g, " "));
}
