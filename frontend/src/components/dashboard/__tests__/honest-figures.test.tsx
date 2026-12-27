import "@testing-library/jest-dom";
import { readFileSync } from "fs";
import { join } from "path";
import { render } from "@testing-library/react";
import { WasteTeaserBanner } from "../WasteTeaserBanner";
import { PaywallOverlay } from "@/components/subscription/PaywallOverlay";

jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn() }) }));

describe("dashboard figures", () => {
  it("draws no made-up trend", () => {
    const page = readFileSync(join(process.cwd(), "src/app/dashboard/page.tsx"), "utf8");
    expect(page).not.toMatch(/Math\.random|sparkline|\+1 this week/i);
  });

  it("leaves every savings total to the priority actions", () => {
    const pages = ["page", "resources/page", "cost-intelligence/page", "scans/page", "impact/page"]
      .map((name) => `src/app/dashboard/${name}.tsx`)
      .concat("src/components/onboarding/ReviewResultsStep.tsx");
    for (const path of pages) {
      const source = readFileSync(join(process.cwd(), path), "utf8");
      expect([path, source.match(/(stats|summary|scan)\??\.(potential_\w*savings|\w*monthly_waste)/)]).toEqual([path, null]);
    }
    const legacyTotals = ["page", "resources/page"].map((name) =>
      readFileSync(join(process.cwd(), `src/app/dashboard/${name}.tsx`), "utf8")
    );
    expect(legacyTotals.join()).not.toMatch(/stats\??\.total_(monthly|annual)_cost/);
  });

  it("does not call a resource optimized because nothing was checked", () => {
    const page = readFileSync(
      join(process.cwd(), "src/app/dashboard/cost-intelligence/page.tsx"),
      "utf8"
    );
    expect(page).not.toMatch(/\bOptimized\b/);
  });

  it("names no retired plan and does not call every saving waste", () => {
    const { container } = render(
      <>
        <PaywallOverlay isLocked resourceCount={6}>
          <p />
        </PaywallOverlay>
        <WasteTeaserBanner resourceCount={6} byType={{ volume: 6 }} />
      </>
    );
    expect(container).not.toHaveTextContent(/\bPro\b|waste|orphan|\$/i);
  });
});
