import "@testing-library/jest-dom";
import { readFileSync } from "fs";
import { join } from "path";
import { render, screen } from "@testing-library/react";
import { CostByType } from "../CostByType";
import { WasteTeaserBanner } from "../WasteTeaserBanner";
import { PaywallOverlay } from "@/components/subscription/PaywallOverlay";

jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn() }) }));

describe("dashboard figures", () => {
  it("ranks types by money, with their amount, not by number of resources", () => {
    render(
      <CostByType
        countByType={{ snapshot: 3, volume: 1 }}
        costByType={{ snapshot: 25, volume: 75 }}
        icons={{}}
        formatType={(type) => type}
      />
    );
    const [first, second] = screen.getAllByRole("listitem");
    expect(first).toHaveTextContent("volume1 resource$75.00/mo75.0% of possible savings");
    expect(second).toHaveTextContent("snapshot3 resources$25.00/mo25.0% of possible savings");
  });

  it("does not divide by zero when nothing can be saved", () => {
    render(<CostByType countByType={{ a: 1 }} costByType={{ a: 0 }} icons={{}} formatType={String} />);
    expect(screen.getByRole("listitem")).toHaveTextContent("0.0% of possible savings");
  });

  it("draws no made-up trend", () => {
    const page = readFileSync(join(process.cwd(), "src/app/dashboard/page.tsx"), "utf8");
    expect(page).not.toMatch(/Math\.random|sparkline|\+1 this week/i);
  });

  it("names no retired plan and does not call every saving waste", () => {
    const { container } = render(
      <>
        <PaywallOverlay isLocked resourceCount={6} monthlyCost={508}>
          <p />
        </PaywallOverlay>
        <WasteTeaserBanner resourceCount={6} monthlyCost={508} byType={{ volume: 6 }} />
      </>
    );
    expect(container).not.toHaveTextContent(/\bPro\b|waste|orphan/i);
  });
});
