import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from '../App';
import { ThemeProvider } from '../contexts/ThemeContext';
import ApiService from '../services/api';
import reviewApi from '../services/reviewApi';
import { getSalesOverview } from '../services/salesOverview';

/** An owner's CRM: the totals, their own profile, and no way to anything the server refuses. */

jest.mock('axios', () => {
  const inst: any = {
    interceptors: { request: { use: () => 0 }, response: { use: () => 0 } },
    get: () => new Promise(() => {}),
    post: () => new Promise(() => {}),
    patch: () => new Promise(() => {}),
    delete: () => new Promise(() => {}),
    defaults: { headers: { common: {} } },
  };
  return { __esModule: true, default: { create: () => inst, ...inst }, create: () => inst };
});
jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: mockUser, isAuthenticated: true, loading: false, logout: jest.fn() }),
}));
jest.mock('../services/salesOverview', () => ({ getSalesOverview: jest.fn(), getSalesDeals: jest.fn() }));

const mockUser = { id: 'u-1', username: 'fixture', first_name: 'Fixture', last_name: 'Owner', role: 'Owner', is_active: true };
const overview = getSalesOverview as jest.Mock;

const figure = (count: number, values: any[] = []) => ({ count, zones: count * 2, zones_missing: 0, values, value_missing: 0 });
const thb = (total: string) => [{ currency: 'THB', total }];
const both = [...thb('9000.00'), { currency: 'USD', total: '500.00' }];
const line = (key: string, count = 0) => ({ key, open: figure(count), won: figure(0), lost: figure(0), won_month: figure(0) });
const totals = {
  as_of: '2026-12-24', year: 2026, years: [2026, 2025], scope: {}, visibility: 'totals',
  totals: { open: figure(7, both), won: figure(3, thb('4000.00')), lost: figure(1), won_month: figure(1), decided: figure(4) },
  win_rate: 75, won_previous: figure(2), won_previous_year: figure(5), previous_until: '2025-12-24',
  lines: [line('beatbreeze_thailand', 5), line('not_set', 2)], separate: [line('renewals', 9), line('prospects')],
  stages: [{ stage: 'Contacted', cell: figure(7, both) }],
  months: Array.from({ length: 12 }, (_, i) => ({ month: i + 1, current: figure(i === 2 ? 3 : 0), previous: figure(0) })),
  lost_reasons: [{ key: 'price', label: 'Price', cell: figure(1) }], undated: { won: figure(1), lost: figure(0) },
  kind_not_set: figure(2), duplicates: 1,
  targets: { status: 'set', rows: [{ entity: 'th', currency: 'THB', months_set: 12, target_value: '10000.00', target_deals: 5, won: figure(3, thb('4000.00')) }] },
};

const width = (phone: boolean) => {
  window.matchMedia = ((query: string) => ({
    matches: phone ? /max-width/.test(query) : /min-width/.test(query) && !/max-width/.test(query),
    media: query, addListener: () => {}, removeListener: () => {}, addEventListener: () => {}, removeEventListener: () => {},
  })) as any;
};
const open = (url: string) => render(
  <MemoryRouter initialEntries={[url]}><ThemeProvider><App /></ThemeProvider></MemoryRouter>
);

const matchMediaBefore = window.matchMedia;
const calls: jest.SpyInstance[] = [];
beforeEach(() => {
  mockUser.role = 'Owner';
  overview.mockReset().mockResolvedValue(totals);
  jest.spyOn(console, 'error').mockImplementation(() => {});
  calls.length = 0;
  calls.push(
    jest.spyOn(ApiService, 'getAIEmailDraftPendingCount').mockResolvedValue({ count: 3 } as any),
    jest.spyOn(reviewApi, 'getSettings').mockResolvedValue({ proposals_enabled: true } as any),
    jest.spyOn(reviewApi, 'openCount').mockResolvedValue(4),
  );
});
afterEach(() => {
  window.matchMedia = matchMediaBefore;
  jest.restoreAllMocks();
});

const linksOf = (el: HTMLElement) => within(el).queryAllByRole('link').map((a) => a.getAttribute('href'));

it.each([['desktop', false], ['phone', true]])('on a %s an owner lands on the totals and finds no way to a refusal', async (_name, phone) => {
  width(phone);
  open('/');
  expect(await screen.findByText('75%')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Sales overview' })).toBeInTheDocument();
  const main = screen.getByRole('main');

  // Sums, win rate and trends, with currencies apart.
  expect(within(main).getAllByText('THB 9,000').length).toBeGreaterThan(0);
  expect(within(main).getAllByText('USD 500').length).toBeGreaterThan(0);
  expect(main).toHaveTextContent('3 won of 4 closed');
  expect(main).toHaveTextContent('2 by 24 Dec 2025');
  expect(main).toHaveTextContent('THB 4,000 of THB 10,000 (40%)');
  expect(screen.getByRole('table', { name: 'Deals by view' })).toHaveTextContent('Renewals9');
  expect(screen.getByRole('img', { name: 'Won in Mar 2026: 3 deals' })).toBeInTheDocument();
  expect(main).toHaveTextContent('Why deals were lost in 2026');

  // Nothing to click through to, nothing that is about a single deal.
  expect(linksOf(main)).toEqual([]);
  expect(screen.queryByRole('button', { name: /export/i })).toBeNull();
  expect(screen.queryByLabelText('Industry')).toBeNull();
  expect(main).not.toHaveTextContent(/biggest|follow-up|industry|opens the deals|brought in by/i);

  // The menu, the shortcuts and the top bar.
  const buttons = screen.getAllByRole('button').filter((b) => !main.contains(b)).map((b) => b.getAttribute('aria-label') || b.textContent || '');
  expect(buttons.filter((b) => /today|dashboard|deals|companies|opportunit|contract|task|search|review|quote|invoice/i.test(b))).toEqual([]);
  if (phone) {
    const shortcuts = within(screen.getByRole('navigation', { name: 'Shortcuts' })).getAllByRole('button').map((b) => b.textContent);
    expect(shortcuts).toEqual(['Sales', 'My profile', 'Menu']);
  }
  for (const call of calls) expect(call).not.toHaveBeenCalled();
});

it('an Admin still has the search and the links, so the checks above can fail', async () => {
  mockUser.role = 'Admin';
  open('/sales');
  await screen.findByText('75%');
  expect(screen.getByRole('button', { name: /export/i })).toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: /search/i }).length).toBeGreaterThan(0);
  expect(screen.getByLabelText('Industry')).toBeInTheDocument();
  for (const call of calls.slice(0, 2)) expect(call).toHaveBeenCalled();
});

it('the table of months has no links either', async () => {
  open('/sales');
  fireEvent.click(await screen.findByRole('button', { name: 'Show table' }));
  const table = screen.getByRole('table', { name: 'Deals won by month' });
  expect(linksOf(table)).toEqual([]);
  expect(table).toHaveTextContent('Mar0036');
});

it('an industry typed into the address is not sent, a tab and a year are', async () => {
  open('/sales?industry=Hotels&year=2025');
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith({ year: '2025' }));
  fireEvent.click(await screen.findByRole('tab', { name: 'Partners' }));
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith({ section: 'partners', year: '2025' }));
});

it.each(['/sales/deals?outcome=open', '/today', '/needs-fixing', '/dashboard', '/opportunities', '/opportunities/1'])(
  '%s does not open', (url) => {
    open(url);
    expect(screen.getByText('Access Denied')).toBeInTheDocument();
  });

it('an unknown address leads back to the totals', async () => {
  open('/nowhere');
  fireEvent.click(await screen.findByRole('button', { name: 'Go to Sales overview' }));
  expect(await screen.findByText('75%')).toBeInTheDocument();
});

it('the profile page offers details and password, and no mailbox', async () => {
  jest.spyOn(ApiService, 'getMyProfile').mockResolvedValue({ ...mockUser, date_joined: '2026-01-01T00:00:00Z' } as any);
  open('/profile');
  expect(await screen.findByRole('button', { name: 'Change Password' })).toBeInTheDocument();
  expect(screen.queryByText('Your mailbox')).toBeNull();
  expect(screen.queryByText(/mailbox/i)).toBeNull();
});
