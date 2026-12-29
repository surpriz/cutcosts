import { Suspense } from "react";
import { AzureConsentReturn } from "@/components/accounts/AzureConsentReturn";

export default function AzureConsentPage() {
  return (
    <Suspense fallback={null}>
      <AzureConsentReturn />
    </Suspense>
  );
}
