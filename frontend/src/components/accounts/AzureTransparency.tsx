"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { ArrowRight, Ban, Check } from "lucide-react";
import { AZURE_ROLE } from "@/lib/security/facts";
import {
  azureExclusions,
  azureIsReadOnly,
  azureReadsNoData,
} from "@/lib/security/azure-transparency";

interface ItemProps {
  kind: "read" | "never";
  title: string;
  body: string;
  operations?: string[];
}

function Item({ kind, title, body, operations }: ItemProps) {
  const t = useTranslations("azureTransparency");
  const Icon = kind === "read" ? Check : Ban;
  return (
    <li className="flex gap-3">
      <Icon
        aria-hidden
        className={`mt-1 h-4 w-4 flex-shrink-0 ${kind === "read" ? "text-green-700" : "text-red-700"}`}
      />
      <div className="min-w-0">
        <p className="font-semibold text-gray-900">{title}</p>
        <p className="text-sm text-gray-700">{body}</p>
        {operations && (
          <details className="mt-1 text-xs text-gray-600">
            <summary className="cursor-pointer">
              {t("showOperations", { count: operations.length })}
            </summary>
            <ul className="mt-1 break-all font-mono">
              {operations.map((operation) => (
                <li key={operation}>{operation}</li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </li>
  );
}

/** What CutCosts reads and never touches, shown before any Azure connection. */
export function AzureTransparency({
  onContinue,
  onCancel,
}: {
  onContinue: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("azureTransparency");

  return (
    <section
      aria-labelledby="azure-transparency-title"
      className="space-y-6 rounded-2xl border-2 border-blue-200 bg-white p-6 shadow-xl md:p-8"
    >
      <div>
        <h2 id="azure-transparency-title" className="text-2xl font-bold text-gray-900">
          {t("title")}
        </h2>
        <p className="mt-2 text-sm text-gray-600">{t("intro")}</p>
      </div>

      <div className="grid gap-6 md:grid-cols-2">
        <div className="rounded-xl border border-green-200 bg-green-50 p-5">
          <h3 className="mb-4 text-lg font-bold text-gray-900">{t("readsTitle")}</h3>
          <ul className="space-y-4">
            {["inventory", "security", "costs"].map((name) => (
              <Item
                key={name}
                kind="read"
                title={t(`reads.${name}.title`)}
                body={t(`reads.${name}.body`)}
              />
            ))}
          </ul>
          <p className="mt-4 break-all font-mono text-xs text-gray-600">
            {t("permission", { name: AZURE_ROLE.actions.join(", ") })}
          </p>
          <p className="mt-4 border-t border-green-200 pt-4 text-sm text-gray-700">
            {t("readsNote")}
          </p>
        </div>

        <div className="rounded-xl border border-red-200 bg-red-50 p-5">
          <h3 className="mb-4 text-lg font-bold text-gray-900">{t("neverTitle")}</h3>
          <ul className="space-y-4">
            {azureIsReadOnly() && (
              <Item kind="never" title={t("never.write.title")} body={t("never.write.body")} />
            )}
            {azureReadsNoData() && (
              <Item kind="never" title={t("never.data.title")} body={t("never.data.body")} />
            )}
            {azureExclusions().map(([category, operations]) => (
              <Item
                key={category}
                kind="never"
                title={t(`never.${category}.title`)}
                body={t(`never.${category}.body`)}
                operations={operations}
              />
            ))}
          </ul>
          <p className="mt-4 border-t border-red-200 pt-4 text-sm text-gray-700">
            {t("neverNote")}
          </p>
        </div>
      </div>

      <Link
        href="/security"
        target="_blank"
        className="inline-block text-sm font-medium text-blue-700 hover:underline"
      >
        {t("details")}
      </Link>

      <div className="flex flex-col gap-3 sm:flex-row">
        <button
          type="button"
          onClick={onContinue}
          className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-blue-600 px-6 py-3 font-semibold text-white hover:bg-blue-700"
        >
          {t("continue")}
          <ArrowRight aria-hidden className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded-xl border-2 border-gray-300 px-6 py-3 font-semibold text-gray-700 hover:bg-gray-50"
        >
          {t("cancel")}
        </button>
      </div>
    </section>
  );
}
