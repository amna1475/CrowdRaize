import type { Frequency } from "./types";

/** Calendar periods in UTC, like distributions/periods.py. Dates are plain `YYYY-MM-DD` text. */
export type Period = { start: string; end: string };
export const FREQUENCY_LABEL: Record<Frequency, string> = { monthly: "Month", quarterly: "Quarter", annually: "Year" };
const MONTHS: Record<Frequency, number> = { monthly: 1, quarterly: 3, annually: 12 };
const iso = (d: Date) => d.toISOString().slice(0, 10);

/** The last `count` periods that have ended, newest first. */
export function endedPeriods(frequency: Frequency, count: number, now = new Date()): Period[] {
  const size = MONTHS[frequency];
  const first = Math.floor(now.getUTCMonth() / size) * size;
  return Array.from({ length: count }, (_, i) => ({ start: iso(new Date(Date.UTC(now.getUTCFullYear(), first - size * (i + 1), 1))), end: iso(new Date(Date.UTC(now.getUTCFullYear(), first - size * i, 0))) }));
}

/** "Q1 2027", "March 2027" or "2027". */
export function periodLabel(start: string, frequency: Frequency): string {
  const [year, month] = start.split("-");
  if (frequency === "annually") return year!;
  if (frequency === "quarterly") return `Q${Math.ceil(Number(month) / 3)} ${year}`;
  return new Date(`${start}T00:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
}

export const plainDate = (date: string) => new Date(`${date}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
