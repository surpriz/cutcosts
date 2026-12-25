"use client";

import { BackToTop } from "@/components/layout/BackToTop";
import { DemoBanner } from "@/components/layout/DemoBanner";

export default function DashboardRoutesLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <>
      <DemoBanner />
      {children}
      <BackToTop />
    </>
  );
}
