import { dayAfter, termEnd, termMonths } from './contractTerm';
import { formatCalendarDate, parseCalendarDate } from './calendarDate';
import { isTemporaryInvoiceNumber } from './invoiceNumber';

// The same cases as crm_app/tests/test_go_live_screen_rules.py.
test.each([
  ['2027-01-01', 12, '2027-12-31'],
  ['2027-01-15', 12, '2028-01-14'],
  ['2027-03-01', 12, '2028-02-29'],
  ['2028-03-01', 12, '2029-02-28'],
  ['2028-02-29', 12, '2029-02-28'],
  ['2028-02-29', 48, '2032-02-28'],
  ['2027-01-31', 1, '2027-02-28'],
  ['2027-01-31', 12, '2028-01-30'],
  ['2027-08-31', 1, '2027-09-30'],
  ['2027-02-01', 1, '2027-02-28'],
  ['2027-01-01', 24, '2028-12-31'],
])('a term from %s of %i months ends %s, and reads back as that many months', (start, months, end) => {
  expect(formatCalendarDate(termEnd(parseCalendarDate(start)!, months))).toBe(end);
  expect(termMonths(parseCalendarDate(start)!, parseCalendarDate(end)!)).toBe(months);
});

test('a term that is not of whole months is rounded down', () => {
  expect(termMonths(parseCalendarDate('2027-01-01')!, parseCalendarDate('2028-01-01')!)).toBe(12);
  expect(termMonths(parseCalendarDate('2027-01-15')!, parseCalendarDate('2027-03-10')!)).toBe(1);
  expect(termMonths(parseCalendarDate('2027-01-15')!, parseCalendarDate('2027-01-20')!)).toBe(1);
});

test('a renewal starts the day after', () => {
  expect(formatCalendarDate(dayAfter(parseCalendarDate('2027-12-31')!))).toBe('2028-01-01');
  expect(formatCalendarDate(dayAfter(parseCalendarDate('2028-02-28')!))).toBe('2028-02-29');
});

test('numbers of the CRM are told from QuickBooks numbers', () => {
  ['', undefined, 'DRAFT-0001', 'INV-TH-2027-0001', 'inv-hk-2027-001', ' INV-HK-2027-0001 ', 'INV-20260212-264']
    .forEach((n) => expect(isTemporaryInvoiceNumber(n)).toBe(true));
  ['HK270001', 'TH270012', 'INV-TEST-1', '1042'].forEach((n) => expect(isTemporaryInvoiceNumber(n)).toBe(false));
});
