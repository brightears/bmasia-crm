import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import SalesOverview from './SalesOverview';
import SalesDeals from './SalesDeals';
import { getSalesDeals, getSalesOverview } from '../services/salesOverview';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => ({ __esModule: true, default: {} }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: 'Admin' } }) }));
jest.mock('../services/salesOverview', () => ({ getSalesOverview: jest.fn(), getSalesDeals: jest.fn() }));

const overview = getSalesOverview as jest.Mock;
const dealList = getSalesDeals as jest.Mock;

const cell = (count: number, filters: any = {}, values: any[] = [], over: any = {}) => ({
  count, zones: count * 2, zones_missing: 0, values, value_missing: 0, filters, ...over,
});
const none = cell(0);
const deal = {
  id: 'o-1', name: 'Fixture deal', company: 'c-1', company_name: 'Fixture Resort', country: 'Thailand', industry: 'Hotels',
  industry_label: 'Hotels & Resorts', product: '', kind: 'new', market: 'thailand', section: 'sales', stage: 'Contacted', value: '9000.00',
  currency: 'THB', zone_count: 3, probability: 40, owner_name: '', follow_up_date: '2026-12-20', next_step: '', days_overdue: 4,
  expected_close_date: null, actual_close_date: null, lost_reason: '', lost_reason_label: '', partner_name: '', lead_source: '',
};
const line = (key: string, open = none) => ({ key, open, won: none, lost: none, won_month: none });

const full = {
  as_of: '2026-12-24', year: 2026, years: [2026, 2025], scope: {}, visibility: 'all',
  totals: {
    open: cell(7, { outcome: 'open' }, [{ currency: 'THB', total: '9000.00' }, { currency: 'USD', total: '500.00' }]),
    won: cell(3, { outcome: 'won', closed_year: '2026' }), lost: cell(1, { outcome: 'lost', closed_year: '2026' }),
    won_month: none, decided: cell(4, { outcome: 'decided', closed_year: '2026' }),
  },
  win_rate: 75, won_previous: cell(2, { outcome: 'won', closed_year: '2025', closed_until: '2025-12-24' }), won_previous_year: cell(2),
  lines: [line('beatbreeze_thailand', cell(5, { product: 'beatbreeze' })), line('undecided'), line('not_set', cell(2, { product: 'not_set' }))],
  separate: [line('renewals', cell(9, { section: 'renewals', outcome: 'open' })), line('prospects')],
  stages: [{ stage: 'Contacted', cell: cell(7, { stage: 'Contacted' }) }],
  months: Array.from({ length: 12 }, (_, i) => ({ month: i + 1, current: none, previous: none })),
  lost_reasons: [{ key: 'price', label: 'Price', cell: cell(1, { reason: 'price' }) }],
  industries: [], biggest: [{ currency: 'THB', cell: cell(1, { currency: 'THB' }), deals: [deal] }],
  overdue: { cell: cell(1, { overdue: '1' }), deals: [deal] }, no_follow_up: none, undated: { won: none, lost: none },
  via_partner: { open: none, won: none }, kind_not_set: none, targets: { status: 'none', rows: [] }, duplicates: 0,
};
const empty = {
  ...full,
  totals: { open: none, won: none, lost: none, won_month: none, decided: none }, win_rate: null, won_previous: none, won_previous_year: none, lines: [], separate: [],
  stages: [], lost_reasons: [], biggest: [], overdue: { cell: none, deals: [] },
};

let address = '';
const Where: React.FC = () => {
  const l = useLocation();
  address = l.pathname + l.search;
  return null;
};
const renderAt = (url: string) => render(
  <MemoryRouter initialEntries={[url]}>
    <Where />
    <Routes>
      <Route path="/sales" element={<SalesOverview />} />
      <Route path="/sales/deals" element={<SalesDeals />} />
    </Routes>
  </MemoryRouter>
);

beforeEach(() => {
  overview.mockReset().mockResolvedValue(full);
  dealList.mockReset().mockResolvedValue({ as_of: '2026-12-24', filters: {}, visibility: 'all', total: cell(1, {}, [{ currency: 'THB', total: '9000.00' }]), deals: [deal] });
});

it('a figure opens the list with the filters it was counted with, and the way back keeps the view', async () => {
  renderAt('/sales?view=beatbreeze_thailand&year=2026');
  fireEvent.click(await screen.findByRole('link', { name: 'Won in 2026: 3 deals, show list' }));
  expect(address).toBe('/sales/deals?outcome=won&closed_year=2026');
  await waitFor(() => expect(dealList).toHaveBeenCalledWith({ outcome: 'won', closed_year: '2026' }));
  expect(await screen.findByRole('heading', { name: 'Won deals, 2026' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Sales overview' })).toHaveAttribute('href', '/sales?view=beatbreeze_thailand&year=2026');
});

it('a tab asks the server for that view', async () => {
  renderAt('/sales');
  await screen.findByText('75%');
  expect(overview).toHaveBeenLastCalledWith({});
  fireEvent.click(screen.getByRole('tab', { name: 'Soundtrack International' }));
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith({ section: 'sales', product: 'soundtrack', market: 'international' }));
  expect(address).toBe('/sales?view=soundtrack_international');
});

it('shows currencies apart, renewals apart, and undecided apart from not set', async () => {
  renderAt('/sales');
  const table = await screen.findByRole('table', { name: 'Deals by view' });
  expect(screen.getAllByText('THB 9,000').length).toBeGreaterThan(0);
  expect(screen.getByText('USD 500')).toBeInTheDocument();
  expect(within(table).getByText('Undecided, looking at both')).toBeInTheDocument();
  expect(within(table).getByText('Product not set')).toBeInTheDocument();
  expect(within(table).getByText('Counted apart.')).toBeInTheDocument();
  expect(within(table).getByRole('link', { name: 'Open, Renewals: 9 deals, show list' })).toBeInTheDocument();
});

it('says that nothing is recorded instead of showing example figures', async () => {
  overview.mockResolvedValue(empty);
  renderAt('/sales?view=signups');
  expect(await screen.findByText(/no self sign-ups are recorded yet/i)).toBeInTheDocument();
  expect(screen.getByText('No open deals.')).toBeInTheDocument();
  expect(screen.getByText('No deal was lost in 2026.')).toBeInTheDocument();
  expect(screen.getByText('No follow-up is overdue.')).toBeInTheDocument();
  expect(screen.getByText('Nothing won or lost in 2026')).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /show list/ })).toBeNull();
});

it('tells a salesperson that the figures are only their own deals', async () => {
  overview.mockResolvedValue({ ...full, visibility: 'own' });
  renderAt('/sales');
  expect(await screen.findByText(/figures of the deals you own/i)).toBeInTheDocument();
});

it('shows an error, not zeros, when the figures cannot be loaded', async () => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  overview.mockRejectedValue(new Error('down'));
  renderAt('/sales');
  expect(await screen.findByText(/could not be loaded/i)).toBeInTheDocument();
  expect(screen.queryByText('Open deals')).toBeNull();
});

it('the list searches within its filters and links each deal', async () => {
  renderAt('/sales/deals?outcome=open');
  expect(await screen.findByRole('link', { name: 'Fixture deal' })).toHaveAttribute('href', '/opportunities/o-1');
  expect(screen.getByText('1 deal, 2 zones, THB 9,000')).toBeInTheDocument();
  expect(screen.getByText('4 days late')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Search in this list'), { target: { value: 'resort' } });
  await waitFor(() => expect(dealList).toHaveBeenLastCalledWith({ outcome: 'open', q: 'resort' }));
});
