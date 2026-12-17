/**
 * Calendar dates: plain days such as an invoice's due date, "YYYY-MM-DD" in the API and the same day
 * in every time zone. Date pickers work in the browser's local time, so load a stored day with
 * parseCalendarDate and save a picked one with formatCalendarDate. Always use them as a pair:
 * new Date('2026-11-01') is midnight UTC (still 31 October in New York), and toISOString() gives the
 * UTC day (31 October for 1 November 00:00 in Bangkok).
 *
 * Not for moments in time (created_at, a task's due_date): those are full ISO timestamps.
 */

/** Local midnight on the given day; null when empty, an Invalid Date when it is not YYYY-MM-DD. */
export const parseCalendarDate = (value?: string | null): Date | null => {
  if (!value) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return new Date(NaN);
  const date = new Date(2000, 0, 1);
  // Not new Date(y, …): it turns the years 0–99, which a half-typed year passes through, into 19xx.
  date.setFullYear(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  return date;
};

/** The local day of `date` as YYYY-MM-DD. Like toISOString(), it throws on an Invalid Date. */
export const formatCalendarDate = (date: Date): string => {
  if (Number.isNaN(date.getTime())) throw new RangeError('Invalid date');
  const pad = (n: number, length: number) => String(n).padStart(length, '0');
  return `${pad(date.getFullYear(), 4)}-${pad(date.getMonth() + 1, 2)}-${pad(date.getDate(), 2)}`;
};
