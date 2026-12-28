import "@testing-library/jest-dom";
import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import fs from "fs";
import path from "path";
import en from "../../../messages/en.json";
import fr from "../../../messages/fr.json";
import { providerName } from "../providers";
import { useResourceTypeName } from "../useResourceTypeName";

const CHECKS = path.join(__dirname, "../../../../backend/app/checks");

function Name({ type }: { type: string }) {
  return <p>{useResourceTypeName()(type)}</p>;
}

function show(type: string, locale: "en" | "fr") {
  render(
    <NextIntlClientProvider locale={locale} messages={locale === "fr" ? fr : en}>
      <Name type={type} />
    </NextIntlClientProvider>
  );
}

it("names Azure and AWS resources in both languages", () => {
  show("azure_disk", "fr");
  show("ebs_volume", "en");
  expect(screen.getByText("Disque managé")).toBeInTheDocument();
  expect(screen.getByText("EBS volume")).toBeInTheDocument();
});

it("keeps an unknown kind readable", () => {
  show("quantum_toaster", "fr");
  expect(screen.getByText("quantum toaster")).toBeInTheDocument();
});

it("shows short provider names", () => {
  expect([providerName("aws"), providerName("azure"), providerName("other")]).toEqual([
    "AWS",
    "Azure",
    "other",
  ]);
});

// Tests also run where only the frontend is checked out.
(fs.existsSync(CHECKS) ? it : it.skip)("has a name for every kind the checks report", () => {
  const sources = (fs.readdirSync(CHECKS, { recursive: true }) as string[])
    .filter((file) => file.endsWith(".py"))
    .map((file) => fs.readFileSync(path.join(CHECKS, file), "utf8"))
    .join("\n");
  const kinds = Array.from(
    sources.matchAll(/resource_type="([a-z0-9_]+)"|RESOURCE_TYPE = "([a-z0-9_]+)"/g),
    (match) => match[1] ?? match[2] ?? ""
  );
  expect(kinds.length).toBeGreaterThan(10);
  expect(kinds.filter((kind) => !(kind in en.resourceTypes))).toEqual([]);
});
