/**
 * Contract terms in whole months, on calendar days: one year from 1 Jan 2027 ends 31 Dec 2027.
 * The server uses the same rule for renewals and for contracts made from a quote (crm_app/dates.py).
 */

/** The last day of a term of `months` months: the day before the anniversary, or the last day of a month too short for it. */
export const termEnd = (start: Date, months: number): Date => {
  // Moved step by step: new Date(year, …) would turn the years 0-99, which a half-typed year passes through, into 19xx.
  const anniversary = new Date(start);
  anniversary.setDate(1);
  anniversary.setMonth(anniversary.getMonth() + months);
  const lastOfMonth = new Date(anniversary);
  lastOfMonth.setMonth(lastOfMonth.getMonth() + 1, 0);
  if (lastOfMonth.getDate() < start.getDate()) return lastOfMonth;
  anniversary.setDate(start.getDate() - 1); // day 0 is the last day of the month before
  return anniversary;
};

/** The term from start to end in months, at least 1; a term that is not of whole months is rounded down. */
export const termMonths = (start: Date, end: Date): number => {
  const after = dayAfter(end);
  const months = (after.getFullYear() - start.getFullYear()) * 12 + after.getMonth() - start.getMonth();
  const exact = [months, months - 1].find((m) => m > 0 && termEnd(start, m).toDateString() === end.toDateString());
  return Math.max(1, exact ?? (after.getDate() < start.getDate() ? months - 1 : months));
};

/** A renewal starts the day after the old term's last day. */
export const dayAfter = (date: Date): Date => {
  const next = new Date(date);
  next.setDate(next.getDate() + 1);
  return next;
};
