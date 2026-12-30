"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";
import { FindingCard } from "@/components/findings/FindingCard";
import { APIError, findingsAPI } from "@/lib/api";
import type { Finding } from "@/types/findings";

type State = { finding: Finding } | { error: "missing" | "paid" | "failed" } | null;

/** The finding named by the link of a Slack or Teams alert, above the list. */
export function LinkedFinding({ onChanged }: { onChanged: () => void }) {
  const t = useTranslations("findings.linked");
  const [id, setId] = useState<string | null>(null);
  const [state, setState] = useState<State>(null);

  useEffect(() => {
    setId(new URLSearchParams(window.location.search).get("finding"));
  }, []);

  const load = useCallback(async () => {
    if (!id) return;
    try {
      setState({ finding: await findingsAPI.getFinding(id) });
    } catch (cause) {
      const status = cause instanceof APIError ? cause.status : 0;
      setState({
        error: status === 402 ? "paid" : status === 404 || status === 422 ? "missing" : "failed",
      });
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!id || !state) return null;

  const changed = () => {
    void load();
    onChanged();
  };

  return (
    <section aria-labelledby="linked-finding" className="space-y-3">
      <h2 id="linked-finding" className="text-lg font-semibold text-gray-900">
        {t("title")}
      </h2>
      {"error" in state ? (
        <p role="alert" className="rounded-lg border border-gray-300 bg-white p-4 text-gray-900">
          {t(state.error)}
        </p>
      ) : (
        <FindingCard
          key={`${state.finding.id}:${state.finding.status}:${state.finding.environment}`}
          finding={state.finding}
          showFix
          onStatusChanged={changed}
          onResourceCorrected={changed}
        />
      )}
    </section>
  );
}
