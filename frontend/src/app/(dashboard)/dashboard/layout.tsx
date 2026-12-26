"use client";

import { BackToTop } from "@/components/layout/BackToTop";
import { DemoBanner } from "@/components/layout/DemoBanner";
import { LoadFailureBanner } from "@/components/layout/LoadFailureBanner";

export default function DashboardRoutesLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <>
      <DemoBanner />
      <LoadFailureBanner />
      {children}
      <BackToTop />
    </>
  );
}
