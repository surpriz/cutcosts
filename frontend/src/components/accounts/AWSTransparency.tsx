"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { ArrowRight, Ban, Check } from "lucide-react";
import { AWS_ROLE } from "@/lib/security/facts";
import {
  NEVER_CATEGORIES,
  READ_CATEGORIES,
  groupByCategory,
  isReadOnly,
} from "@/lib/security/transparency";

interface AWSTransparencyProps {
  onContinue: () => void;
  onCancel: () => void;
}

interface ItemProps {
  kind: "read" | "never";
  title: string;
  body: string;
  note?: string;
  actions?: string[];
}

function Item({ kind, title, body, note, actions }: ItemProps) {
  const t = useTranslations("awsTransparency");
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
        {note && <p className="mt-1 text-xs text-gray-600">{note}</p>}
        {actions && (
          <details className="mt-1 text-xs text-gray-600">
            <summary className="cursor-pointer">{t("showActions", { count: actions.length })}</summary>
            <ul className="mt-1 break-all font-mono">
              {actions.map((action) => (
                <li key={action}>{action}</li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </li>
  );
}

/** What CutCosts reads and never touches, shown before any AWS connection (V0-05). */
export function AWSTransparency({ onContinue, onCancel }: AWSTransparencyProps) {
  const t = useTranslations("awsTransparency");
  const tSecurity = useTranslations("security.permissions");
  const tRole = useTranslations("awsRole");

  return (
    <section
      aria-labelledby="aws-transparency-title"
      className="space-y-6 rounded-2xl border-2 border-blue-200 bg-white p-6 shadow-xl md:p-8"
    >
      <div>
        <h2 id="aws-transparency-title" className="text-2xl font-bold text-gray-900">
          {t("title")}
        </h2>
        <p className="mt-2 text-sm text-gray-600">{t("intro")}</p>
      </div>

      <div className="grid gap-6 md:grid-cols-2">
        <div className="rounded-xl border border-green-200 bg-green-50 p-5">
          <h3 className="mb-4 text-lg font-bold text-gray-900">{t("readsTitle")}</h3>
          <ul className="space-y-4">
            {AWS_ROLE.managedPolicies.map((name) => (
              <Item
                key={name}
                kind="read"
                title={t(`managed.${name}.title`)}
                body={t(`managed.${name}.body`)}
                note={t("policy", { name })}
              />
            ))}
            {groupByCategory(AWS_ROLE.allow, READ_CATEGORIES).map(([category, actions]) => (
              <Item
                key={category}
                kind="read"
                title={t(`reads.${category}.title`)}
                body={t(`reads.${category}.body`)}
                actions={actions}
              />
            ))}
          </ul>
          <p className="mt-4 border-t border-green-200 pt-4 text-sm text-gray-700">
            {tSecurity("configValues")}
          </p>
        </div>

        <div className="rounded-xl border border-red-200 bg-red-50 p-5">
          <h3 className="mb-4 text-lg font-bold text-gray-900">{t("neverTitle")}</h3>
          <ul className="space-y-4">
            {isReadOnly(AWS_ROLE.allow) && (
              <Item kind="never" title={t("never.write.title")} body={t("never.write.body")} />
            )}
            {groupByCategory(AWS_ROLE.deny, NEVER_CATEGORIES).map(([category, actions]) => (
              <Item
                key={category}
                kind="never"
                title={t(`never.${category}.title`)}
                body={t(`never.${category}.body`)}
                actions={actions}
              />
            ))}
          </ul>
          <p className="mt-4 border-t border-red-200 pt-4 text-sm text-gray-700">
            {tSecurity("deniedBody")}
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
          {tRole("cancel")}
        </button>
      </div>
    </section>
  );
}
