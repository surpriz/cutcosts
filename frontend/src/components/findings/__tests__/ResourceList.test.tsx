import "@testing-library/jest-dom";
import { fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import en from "../../../../messages/en.json";
import { ResourceList } from "../ResourceList";
import type { OrphanResource } from "@/types";

const found = (id: string, estimated_monthly_cost: number | null) =>
  ({ id, estimated_monthly_cost }) as OrphanResource;

const show = (...resources: OrphanResource[]) =>
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      <ResourceList resources={resources} render={(resource) => <p>{resource.id}</p>} />
    </NextIntlClientProvider>
  );

it("keeps the lines that save next to nothing behind a button", () => {
  show(found("fargate", 154), found("bucket-a", 0), found("bucket-b", 0.06));
  expect(screen.getByText("fargate")).toBeInTheDocument();
  expect(screen.queryByText("bucket-a")).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: /^Show 2 findings that save less than \$1/ }));
  expect(screen.getByText("bucket-a")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Hide 2 findings/ })).toBeInTheDocument();
});

it("shows everything when the amounts are locked", () => {
  show(found("locked", null));
  expect(screen.getByText("locked")).toBeInTheDocument();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});
