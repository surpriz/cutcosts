import "@testing-library/jest-dom";
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import fr from "../../../../messages/fr.json";
import { ScanIssueNotice } from "../ScanIssueNotice";

const show = (status: string, error_message: string | null) =>
  render(
    <NextIntlClientProvider locale="fr" messages={fr}>
      <ScanIssueNotice scan={{ status, error_message } as never} />
    </NextIntlClientProvider>
  );

it("does not call a completed scan a failure", () => {
  show("completed", "Controls that could not run: AWS-12 (AccessDeniedException)");
  expect(screen.getByText("Scan terminé, sauf 1 contrôle")).toBeInTheDocument();
  expect(screen.getByText(fr.scanIssue.denied)).toBeInTheDocument();
  expect(screen.queryByText(fr.scanIssue.failed)).not.toBeInTheDocument();
});

it("still reports a scan that failed", () => {
  show("failed", "boom");
  expect(screen.getByText(fr.scanIssue.failed)).toBeInTheDocument();
});

it("shows nothing when all went well", () => {
  expect(show("completed", null).container).toBeEmptyDOMElement();
});
