import { Cell, SalesDeal } from '../services/salesOverview';
import { VIEWS, dealsCsv, dealsPath, filterLabels, filtersFrom, listTitle, missingNote, moneyOf, niceMax } from './salesView';

const cell = (over: Partial<Cell> = {}): Cell => ({ count: 2, zones: 5, zones_missing: 0, values: [], value_missing: 0, filters: {}, ...over });

it('a list address holds the filters and gives the same filters back', () => {
  const filters = { section: 'sales', product: 'beatbreeze', outcome: 'won', closed_year: '2026' };
  const path = dealsPath(filters);
  expect(path).toBe('/sales/deals?section=sales&product=beatbreeze&outcome=won&closed_year=2026');
  expect(filtersFrom(new URLSearchParams(`${path.split('?')[1]}&other=1`))).toEqual(filters);
});

it('names a list by what it holds', () => {
  expect(listTitle({ outcome: 'won', closed_year: '2026', closed_month: '12' })).toBe('Won deals, Dec 2026');
  expect(listTitle({ outcome: 'won', closed_year: '2025', closed_until: '2025-12-24' })).toBe('Won deals, 2025 up to 24 Dec 2025');
  expect(listTitle({ outcome: 'lost', undated: '1' })).toBe('Lost deals without a closing date');
  expect(listTitle({ overdue: '1', outcome: 'open' })).toBe('Overdue follow-ups');
  expect(listTitle({})).toBe('Deals');
});

it('tells a product nobody recorded from a customer who is undecided', () => {
  expect(filterLabels({ product: 'not_set' }, (k) => k)).toEqual(['Product not set']);
  expect(filterLabels({ product: 'undecided' }, (k) => k)).toEqual(['Undecided']);
});

it('keeps currencies on separate lines and says what is missing', () => {
  const t = cell({ values: [{ currency: 'THB', total: '108000.00' }, { currency: 'USD', total: '2160.00' }] as any, value_missing: 1, zones_missing: 2 });
  expect(moneyOf(t)).toEqual(['THB 108,000', 'USD 2,160']);
  expect(missingNote(t)).toBe('1 deal without a value, 2 deals without a zone count');
  expect(missingNote(cell())).toBe('');
});

it('ends the axis on a round number at or above the highest bar', () => {
  expect([0, 3, 4, 7, 12, 95, 100, 230000].map(niceMax)).toEqual([4, 4, 4, 8, 20, 100, 100, 400000]);
});

it('has the four views of the deal list, and no more products than that', () => {
  expect(VIEWS.filter((v) => v.scope.market).map((v) => v.label)).toEqual([
    'Beat Breeze Thailand', 'Beat Breeze International', 'Soundtrack Thailand', 'Soundtrack International',
  ]);
});

it('exports a deal with its currency beside the amount, and no formula a spreadsheet would run', () => {
  const deal = {
    name: '=1+1', company_name: 'Fixture, Resort', product: '', kind: 'new', market: 'thailand', section: 'sales', stage: 'Contacted',
    currency: 'THB', value: null, zone_count: null, probability: 10,
  } as SalesDeal;
  const [head, row] = dealsCsv([deal]).replace('\uFEFF', '').split('\r\n');
  expect(head.startsWith('Deal,Company,')).toBe(true);
  expect(row).not.toMatch(/^"?=/);
  expect(row).toContain('"Fixture, Resort"');
  expect(row).toContain('Not set');
  expect(row).toContain('THB,,');
});
