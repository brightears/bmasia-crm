// An answer that arrives after the filters were changed must not be shown under the new filters,
// and a list that cannot be loaded must not keep showing the rows of the filters before.
import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import ApiService from '../services/api';
import Companies from './Companies';
import Contacts from './Contacts';
import Contracts from './Contracts';
import Invoices from './Invoices';
import Quotes from './Quotes';
import RevenueAccrual from './RevenueAccrual';
import RevenueDashboard from './RevenueDashboard';
import WinBack from './WinBack';

// jsdom cannot measure, and the chart is not what is tested here.
jest.mock('recharts', () => ({ ...jest.requireActual('recharts'), ResponsiveContainer: () => null }));
jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: 'Admin', is_active: true }, hasPermission: () => true }) }));
jest.mock('../services/authService', () => ({ __esModule: true, default: { getCurrentUser: () => null, isAuthenticated: () => true }, authApi: {} }));
jest.mock('../services/api', () => {
  const calls: Record<string, any> = {};
  ['getInvoices', 'getQuotes', 'getContracts', 'getContacts', 'getCompanies', 'getWinBackCandidates', 'getWinBackSummary', 'getRevenueMonthly',
    'getRevenueRecognitionSummary', 'getRevenueRecognitionSchedules', 'regenerateRevenueRecognition'].forEach((name) => { calls[name] = jest.fn(); });
  return {
    __esModule: true,
    default: new Proxy(calls, { get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})) }),
  };
});

// Invented data.
const api = ApiService as any;
type Request = { params: any[]; answer: (value: any) => Promise<void>; fail: () => Promise<void> };
/** Every request waits until the test answers it. */
const held = (name: string): Request[] => {
  const requests: Request[] = [];
  api[name].mockReset().mockImplementation((...params: any[]) => new Promise((resolve, reject) => {
    requests.push({
      params,
      answer: (value) => act(async () => { resolve(value); }),
      fail: () => act(async () => { reject(new Error('offline')); }),
    });
  }));
  return requests;
};
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  api.getWinBackSummary.mockReset().mockResolvedValue({ drafter: 'session' });
});
afterEach(() => jest.restoreAllMocks());

const Search: React.FC = () => {
  const navigate = useNavigate();
  return <>{['first', 'second', 'third'].map((q) => <button key={q} onClick={() => navigate(`?q=${q}`)}>{`search ${q}`}</button>)}</>;
};
const choose = async (filter: string, option: string) => {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: filter }));
  await act(async () => { fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: option })); });
};

const row = (name: string) => ({
  id: name, name, company_name: name, invoice_number: name, quote_number: name, contract_number: name, email: '', contacts: [], line_items: [], currency: 'THB',
  value: 1, total_value: 1, total_amount: 1, status: 'Draft', issue_date: '2026-01-01', due_date: '2026-01-31', start_date: '2026-01-01', end_date: '2026-12-31',
  valid_until: '2026-12-31', created_at: '2026-01-01T00:00:00Z', is_active: true,
});

test.each([
  ['invoices', 'getInvoices', Invoices],
  ['quotes', 'getQuotes', Quotes],
  ['contracts', 'getContracts', Contracts],
  ['contacts', 'getContacts', Contacts],
  ['companies', 'getCompanies', Companies],
])('%s: only the answer to the current filters is shown, and none after a failure', async (what, call, Page) => {
  const requests = held(call);
  render(<MemoryRouter initialEntries={['/x?q=first']}><Search /><Page /></MemoryRouter>);
  await act(async () => { fireEvent.click(screen.getByText('search second')); });
  expect(requests.map((r) => r.params[0].search)).toEqual(['first', 'second']);
  await requests[1].answer({ results: [row('Second row')], count: 1 });
  await requests[0].answer({ results: [row('First row')], count: 1 });
  expect(screen.getAllByText('Second row').length).toBeGreaterThan(0);
  expect(screen.queryByText('First row')).toBeNull();

  await act(async () => { fireEvent.click(screen.getByText('search third')); });
  await requests[2].fail();
  expect(screen.queryByText('Second row')).toBeNull();
  expect(screen.getByText(`The ${what} could not be loaded`)).toBeInTheDocument();
  expect(screen.queryByText(/match (these filters|your search)/)).toBeNull();

  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try Again' })); });
  await requests[3].answer({ results: [row('Third row')], count: 1 });
  expect(screen.getAllByText('Third row').length).toBeGreaterThan(0);
  expect(screen.queryByText(/could not be loaded|Failed to load/)).toBeNull();
});

test('win-back: customers of the product chosen before are not shown', async () => {
  const requests = held('getWinBackCandidates');
  render(<WinBack />);
  await act(async () => {});
  await choose('Product', 'Soundtrack Your Brand');
  const last = requests[requests.length - 1];
  expect(last.params[0].product).toBe('soundtrack');
  const candidate = (name: string) => ({ ...row(name), contract_number: '', product: 'soundtrack', product_display: 'Soundtrack', churned_on: '2026-09-01', status: 'pending_review', status_display: 'To review', churn_reason: 'unknown', zones: 1 });
  await last.answer({ results: [candidate('Second row')] });
  await requests[0].answer({ results: [candidate('First row')] });
  expect(screen.getByText('Second row')).toBeInTheDocument();
  expect(screen.queryByText('First row')).toBeNull();

  await choose('Product', 'Beat Breeze');
  await requests[requests.length - 1].fail();
  expect(screen.queryByText('Second row')).toBeNull();
  expect(screen.getByText('The customers could not be loaded')).toBeInTheDocument();
});

const month = (value: number) => ({ months: [{ month: 1, new: { count: 1, value } }] });

test('revenue: baht figures never stand under dollars, and a failed load leaves no figures', async () => {
  const requests = held('getRevenueMonthly');
  render(<RevenueDashboard />);
  await choose('Company', 'Hong Kong');
  expect(requests.map((r) => r.params.slice(1))).toEqual([['THB', 'bmasia_th'], ['USD', 'bmasia_hk']]);
  await requests[1].answer(month(1000));
  await requests[0].answer(month(77000));
  expect(screen.getAllByText('USD 1,000').length).toBeGreaterThan(0);
  expect(screen.queryByText(/77,000/)).toBeNull();

  await choose('Company', 'Thailand');
  await requests[2].fail();
  expect(screen.queryByText(/1,000/)).toBeNull();
  // Not "THB 0" either: that would be a figure.
  expect(screen.queryByText('THB 0')).toBeNull();
  expect(screen.getByText(/could not be loaded/)).toBeInTheDocument();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try Again' })); });
  await requests[3].answer(month(5000));
  expect(screen.getAllByText('THB 5,000').length).toBeGreaterThan(0);
  expect(screen.queryByText(/could not be loaded/)).toBeNull();
});

test('revenue accrual: figures of the company chosen before are not shown under the other one', async () => {
  const requests = held('getRevenueRecognitionSummary');
  api.getRevenueRecognitionSchedules.mockReset().mockResolvedValue([]);
  render(<RevenueAccrual />);
  // Its filters have no accessible name: year, entity, product.
  const chooseEntity = async (option: string) => {
    fireEvent.mouseDown(screen.getAllByRole('combobox')[1]);
    await act(async () => { fireEvent.click(screen.getByRole('option', { name: option })); });
  };
  const summary = (total: number) => ({ total_invoice_amount: total, schedule_count: 1, recognition_pct: 10, by_product: {} });
  await requests[0].answer(summary(77000));
  expect(screen.getByText('THB 77,000')).toBeInTheDocument();
  await chooseEntity('BMAsia HK');
  expect(screen.queryByText(/77,000/)).toBeNull(); // while the other company loads
  await requests[1].fail();
  expect(screen.queryByText(/77,000/)).toBeNull();
  await chooseEntity('BMAsia Thailand');
  await chooseEntity('BMAsia HK');
  await requests[3].answer(summary(1000));
  await requests[2].answer(summary(88000));
  expect(screen.getByText('USD 1,000')).toBeInTheDocument();
  expect(screen.queryByText(/88,000/)).toBeNull();
});
