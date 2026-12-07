// Match-list helpers shared by Historical Replay and Simulated Live: month groups and date parts.
// Display only; the order of matches is the order the backend sent.

const MONTH_LONG = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
const MONTH_SHORT = new Intl.DateTimeFormat("en-GB", { month: "short", timeZone: "UTC" });

const parse = (isoDate: string) => new Date(`${isoDate}T00:00:00Z`);

/** "2025-06-03" -> { day: "3", month: "Jun" } (calendar dates, so formatted in UTC). */
export function dateParts(isoDate: string): { day: string; month: string } {
  const date = parse(isoDate);
  if (Number.isNaN(date.getTime())) return { day: "", month: isoDate };
  return { day: String(date.getUTCDate()), month: MONTH_SHORT.format(date) };
}

export interface MonthGroup<T> {
  key: string; // "2025-06"
  label: string; // "June 2025"
  items: T[];
}

/** Consecutive matches of the same month, in the order given (the list is sorted by the backend). */
export function groupByMonth<T extends { date: string }>(items: readonly T[]): MonthGroup<T>[] {
  const groups: MonthGroup<T>[] = [];
  for (const item of items) {
    const key = item.date.slice(0, 7);
    const last = groups.at(-1);
    if (last && last.key === key) last.items.push(item);
    else {
      const date = parse(`${key}-01`);
      groups.push({ key, label: Number.isNaN(date.getTime()) ? key : MONTH_LONG.format(date), items: [item] });
    }
  }
  return groups;
}
