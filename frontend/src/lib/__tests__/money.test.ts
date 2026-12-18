import { formatMoney } from "../money";

// Intl uses non-breaking spaces: compare on normalized whitespace.
const plain = (value: string) => value.replace(/[  ]/g, " ");

describe("formatMoney", () => {
  it("formats dollars for an English reader", () => {
    expect(formatMoney(1234.5, "USD", "en")).toBe("$1,234.50");
  });

  it("formats euros for a French reader", () => {
    expect(plain(formatMoney(1234.5, "EUR", "fr"))).toBe("1 234,50 €");
  });

  it("keeps the original currency whatever the locale", () => {
    expect(plain(formatMoney(99, "USD", "fr"))).toBe("99,00 $US");
    expect(formatMoney(99, "EUR", "en")).toBe("€99.00");
  });

  it("accepts decimal strings from the API", () => {
    expect(formatMoney("25.0000", "USD", "en")).toBe("$25.00");
  });

  it("defaults to euros", () => {
    expect(formatMoney(10)).toBe("€10.00");
  });

  it("drops cents in compact mode", () => {
    expect(formatMoney(1234.56, "USD", "en", { compact: true })).toBe("$1,235");
  });

  it.each([null, undefined, "", "abc", Number.NaN])(
    "shows a dash for an unknown amount (%p), never a made-up zero",
    (amount) => {
      expect(formatMoney(amount as never, "USD", "en")).toBe("—");
    }
  );

  it("shows a real zero as zero", () => {
    expect(formatMoney(0, "USD", "en")).toBe("$0.00");
  });

  it("falls back to the code for an invalid currency", () => {
    expect(formatMoney(5, "not-a-code", "en")).toBe("5.00 NOT-A-CODE");
  });
});
