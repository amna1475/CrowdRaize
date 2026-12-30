/** Text and money conversions without floating-point arithmetic. */

const plain = (text: string) => text.trim().replace(/^(-?)\$/, "$1").replace(/,/g, "");

/** "1,250.5" -> "1250.5"; null when it is not a plain decimal number. */
export function decimalText(text: string): string | null {
  const t = plain(text);
  return /^\d+(\.\d{1,10})?$/.test(t) ? t : null;
}

/** Dollars as typed -> whole cents; null when it is not an amount with at most two decimals. */
export function toCents(text: string, { negative = false } = {}): number | null {
  const m = /^(-?)(\d{1,13})(?:\.(\d{1,2}))?$/.exec(plain(text));
  if (!m || (m[1] && !negative)) return null;
  const cents = Number(`${m[2]}${(m[3] ?? "").padEnd(2, "0")}`);
  return m[1] && cents ? -cents : cents;
}

/** A price in dollars -> cents as text, keeping every decimal: "0.0425" -> "4.25". */
export function priceToCents(text: string): string | null {
  const t = decimalText(text);
  if (t === null) return null;
  const [whole = "0", part = ""] = t.split(".");
  const digits = part.padEnd(2, "0");
  const out = `${whole}${digits.slice(0, 2)}`.replace(/^0+(?=\d)/, "");
  return digits.length > 2 ? `${out}.${digits.slice(2)}` : out;
}

/** Cents as text from the calculator -> dollars with up to `digits` decimals. */
export const exactDollars = (cents: string, digits = 6) => new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: digits }).format(Number(cents) / 100);

/** "20.000000" -> "20%", "33.333333" -> "33.333333%". */
export const pctText = (pct: string) => `${pct.includes(".") ? pct.replace(/\.?0+$/, "") : pct}%`;

export function sharesText(shares: string): string {
  const [whole = "0", part] = shares.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return part ? `${grouped}.${part}` : grouped;
}
