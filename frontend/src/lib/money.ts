/**
 * Money is always displayed with its own currency, formatted for the
 * reader's locale. Never write "$" or "€" by hand in a component.
 */
export const DEFAULT_CURRENCY = "EUR";

export interface FormatMoneyOptions {
  /** Drop the cents (dashboards, big totals). Default: false. */
  compact?: boolean;
}

function toNumber(amount: number | string | null | undefined): number | null {
  if (amount === null || amount === undefined || amount === "") return null;
  const value = typeof amount === "string" ? Number(amount) : amount;
  return Number.isFinite(value) ? value : null;
}

/**
 * formatMoney(1234.5, "USD", "en") -> "$1,234.50"
 * formatMoney(1234.5, "EUR", "fr") -> "1 234,50 €"
 *
 * The API sends amounts as decimal strings: both strings and numbers work.
 * An unknown amount gives "—", never a made-up zero.
 */
export function formatMoney(
  amount: number | string | null | undefined,
  currency: string = DEFAULT_CURRENCY,
  locale: string = "en",
  options: FormatMoneyOptions = {}
): string {
  const value = toNumber(amount);
  if (value === null) return "—";

  const digits = options.compact ? 0 : 2;
  try {
    return new Intl.NumberFormat(locale, {
      style: "currency",
      currency: currency.toUpperCase(),
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    }).format(value);
  } catch {
    // Unknown currency code: show the number with the code, never guess a symbol.
    return `${value.toFixed(digits)} ${currency.toUpperCase()}`;
  }
}
