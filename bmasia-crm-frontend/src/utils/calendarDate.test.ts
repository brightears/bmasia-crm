import { formatCalendarDate, parseCalendarDate } from './calendarDate';

// The time zones themselves are covered with the real forms in components/calendarDates.*.test.tsx.
test.each(['2026-11-01', '2024-02-29', '2026-12-31', '1905-06-15', '0202-01-01', '0002-11-01'])(
  '%s is read as local midnight and written back unchanged', (day) => {
    const date = parseCalendarDate(day)!;
    expect([date.getHours(), date.getMinutes()]).toEqual([0, 0]);
    expect(formatCalendarDate(date)).toBe(day);
  },
);

test('the time of day does not matter when writing', () => {
  expect(formatCalendarDate(new Date(2026, 10, 1, 0, 0))).toBe('2026-11-01');
  expect(formatCalendarDate(new Date(2026, 10, 1, 23, 59))).toBe('2026-11-01');
});

test('empty values are null; anything else that is not a plain day is invalid and is never written', () => {
  expect(parseCalendarDate('')).toBeNull();
  expect(parseCalendarDate(null)).toBeNull();
  expect(parseCalendarDate(undefined)).toBeNull();
  const timestamp = parseCalendarDate('2026-11-01T00:00:00Z')!;
  expect(timestamp.getTime()).toBeNaN();
  expect(() => formatCalendarDate(timestamp)).toThrow(RangeError);
});
