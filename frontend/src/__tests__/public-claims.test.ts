/**
 * Guards the public site against claims we cannot back up (V0-01) and
 * legal pages that contradict reality (V0-18).
 */
import fs from "fs";
import path from "path";

const SRC = path.join(__dirname, "..");

const PUBLIC_PATHS = [
  "app/page.tsx",
  "app/layout.tsx",
  "app/pricing",
  "app/legal",
  "components/landing",
  "components/layout",
  "components/seo",
  "components/onboarding",
  "components/legal",
];

const BANNED: Array<[string, RegExp]> = [
  ["ISO 27001 badge", /ISO\s?27001/i],
  ["SOC 2 badge", /SOC\s?2/i],
  ["team count", /Trusted by|hundreds of teams|500\+/i],
  ["savings total", /2\.4M/],
  ["resource count", /50,?000\+/],
  ["uptime SLA", /99\.9|SLA guaranteed/i],
  ["fake testimonial", /TechCorp|James Davis/],
  ["fake rating", /aggregateRating|ratingValue|ratingCount/],
  ["savings percentage", /(save|reduce)[^."'\n]{0,30}up to \d+%/i],
  ["expired offer date", /priceValidUntil/],
  // V0-18: legal pages must match reality
  ["template placeholder", /\[(YOUR|Your|SIRET|CITY|EU \/)[^\]]*\]/],
  ["former US host", /Database Mart|yourserver|League City/],
  ["analytics we do not run", /Google Analytics|\b_ga\b/],
  // Production runs in AWS eu-north-1 (Stockholm), nowhere else
  ["wrong hosting region", /\bParis\b|eu-west-3/],
];

// Marketing pages only: the legal pages still describe accounts connected
// before Azure and GCP were frozen.
const MARKETING_ONLY: Array<[string, RegExp]> = [["GCP support claim", /\bGCP\b/]];

function collect(rel: string): string[] {
  const abs = path.join(SRC, rel);
  if (!fs.existsSync(abs)) return [];
  if (fs.statSync(abs).isFile()) return [abs];
  return fs
    .readdirSync(abs)
    .flatMap((name) => collect(path.join(rel, name)))
    .filter((f) => /\.(tsx?|json)$/.test(f));
}

const files = PUBLIC_PATHS.flatMap(collect);
const marketingFiles = files.filter((f) => !f.includes(`${path.sep}legal${path.sep}`));

describe("public site claims", () => {
  it("scans some files", () => {
    expect(files.length).toBeGreaterThan(10);
  });

  it.each(BANNED)("contains no %s", (_label, pattern) => {
    const hits = files.filter((f) => pattern.test(fs.readFileSync(f, "utf8")));
    expect(hits.map((f) => path.relative(SRC, f))).toEqual([]);
  });

  it.each(MARKETING_ONLY)("marketing pages contain no %s", (_label, pattern) => {
    const hits = marketingFiles.filter((f) => pattern.test(fs.readFileSync(f, "utf8")));
    expect(hits.map((f) => path.relative(SRC, f))).toEqual([]);
  });
});
