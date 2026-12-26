import { Metadata } from "next";
import { DemoBanner } from "@/components/layout/DemoBanner";
import { OnboardingWizard } from "@/components/onboarding";

export const metadata: Metadata = {
  title: "Get Started | CutCosts",
  description: "Welcome to CutCosts - Let's get you set up to start detecting cloud waste",
};

/**
 * Onboarding Page
 *
 * Main onboarding wizard page that guides new users through setup
 */
export default function OnboardingPage() {
  return (
    <>
      <DemoBanner />
      <OnboardingWizard />
    </>
  );
}
