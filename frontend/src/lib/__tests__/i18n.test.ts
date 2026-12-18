import en from "../../../messages/en.json";
import fr from "../../../messages/fr.json";
import { defaultLocale, isLocale, localeFromAcceptLanguage, locales } from "../../i18n/config";
import { parseEnabledProviders } from "../providers";

type Messages = { [key: string]: string | Messages };

function keysOf(messages: Messages, prefix = ""): string[] {
  return Object.entries(messages).flatMap(([key, value]) =>
    typeof value === "string" ? [`${prefix}${key}`] : keysOf(value, `${prefix}${key}.`)
  );
}

describe("translations", () => {
  it("has English as default and French as first translation", () => {
    expect(defaultLocale).toBe("en");
    expect(locales).toEqual(["en", "fr"]);
  });

  it("has exactly the same keys in every locale", () => {
    expect(keysOf(fr).sort()).toEqual(keysOf(en).sort());
  });

  it("has no empty message", () => {
    for (const messages of [en, fr]) {
      const empty = keysOf(messages).filter((key) => {
        const value = key.split(".").reduce<unknown>((node, part) => (node as Messages)[part], messages);
        return typeof value !== "string" || value.trim() === "";
      });
      expect(empty).toEqual([]);
    }
  });

  it("never shows the old brand", () => {
    expect(JSON.stringify([en, fr]).toLowerCase()).not.toContain("cloudwaste");
  });
});

describe("locale detection", () => {
  it("validates locales", () => {
    expect(isLocale("fr")).toBe(true);
    expect(isLocale("de")).toBe(false);
    expect(isLocale(undefined)).toBe(false);
  });

  it("reads the browser language", () => {
    expect(localeFromAcceptLanguage("fr-FR,fr;q=0.9,en;q=0.8")).toBe("fr");
    expect(localeFromAcceptLanguage("de-DE,en;q=0.8")).toBe("en");
    expect(localeFromAcceptLanguage("de-DE")).toBe("en");
    expect(localeFromAcceptLanguage(null)).toBe("en");
  });
});

describe("enabled providers", () => {
  it("only AWS accepts new connections by default", () => {
    expect(parseEnabledProviders(undefined)).toEqual(["aws"]);
  });

  it("reads a comma-separated list and ignores unknown names", () => {
    expect(parseEnabledProviders("aws, Azure ,nope")).toEqual(["aws", "azure"]);
  });

  it("never ends up with no provider at all", () => {
    expect(parseEnabledProviders("nope")).toEqual(["aws"]);
  });
});
