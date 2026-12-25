import "@testing-library/jest-dom";
import { render, screen } from "@testing-library/react";
import { OnboardingBanner } from "../OnboardingBanner";

const state = {
  checklistItems: [],
  isChecklistComplete: false,
  dismissed: false,
  firstScanCompleted: false,
  progressPercentage: 20,
};
jest.mock("@/hooks/useOnboarding", () => ({ useOnboarding: () => state }));

it("guides a new user, then leaves the screen to the results", () => {
  const { rerender, container } = render(<OnboardingBanner />);
  expect(screen.getByText(/Complete Your Setup/)).toBeInTheDocument();

  state.firstScanCompleted = true;
  rerender(<OnboardingBanner />);

  expect(container).toBeEmptyDOMElement();
});
