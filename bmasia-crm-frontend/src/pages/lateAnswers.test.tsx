// A late answer or a failed load must never leave the figures of the earlier choice (baht) under the new one (dollars),
// and deleting the only row of the last page shows the page before it. Invented data only.
import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import ApiService from '../services/api';
import AccountsPayable from './AccountsPayable';
import AccountsReceivable from './AccountsReceivable';
import BalanceSheet from './BalanceSheet';
import CashFlow from './CashFlow';
import Companies from './Companies';
import Contacts from './Contacts';
import Contracts from './Contracts';
import Dashboard from './Dashboard';
import Invoices from './Invoices';
import Opportunities from './Opportunities';
import ProfitLoss from './ProfitLoss';
import Quotes from './Quotes';
import SalesTargets from './SalesTargets';

// jsdom cannot measure, and the charts are not what is tested here.
jest.mock('recharts', () => ({ ...jest.requireActual('recharts'), ResponsiveContainer: () => <div>chart</div> }));
jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: 'Admin', is_active: true }, hasPermission: () => true }) }));
jest.mock('../services/authService', () => ({ __esModule: true, default: { getCurrentUser: () => null, isAuthenticated: () => true }, authApi: {} }));
jest.mock('../services/api', () => {
  const calls: Record<string, any> = {};
  ['getAPAgingReport', 'getARAgingReport', 'getDashboardStats', 'getOpportunities', 'getInvoices', 'getQuotes', 'getContracts', 'getContacts', 'getCompanies',
    'deleteOpportunity', 'deleteInvoice', 'deleteQuote', 'deleteContract', 'deleteContact', 'deleteCompany'].forEach((name) => { calls[name] = jest.fn(); });
  return {
    __esModule: true,
    default: new Proxy(calls, { get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})) }),
  };
});

const api = ApiService as any;
type Request = { params: any[]; answer: (value: any) => Promise<void>; fail: () => Promise<void> };
/** Every request waits until the test answers it. */
const hold = (mock: jest.Mock): Request[] => {
  const requests: Request[] = [];
  mock.mockReset().mockImplementation((...params: any[]) => new Promise((resolve, reject) => {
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
  jest.spyOn(window, 'confirm').mockReturnValue(true);
});
afterEach(() => jest.restoreAllMocks());

/** The select that stands under this label; some pages do not link the two. */
const choose = async (label: string, option: string | RegExp) => {
  const select = screen.getAllByText(label, { selector: 'label' })[0].parentElement!.querySelector('[role="combobox"]')!;
  fireEvent.mouseDown(select);
  await act(async () => { fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: option })); });
};
const chooseStage = async (now: string, option: string) => {
  fireEvent.mouseDown(screen.getAllByRole('combobox').find((box) => box.textContent === now)!);
  await act(async () => { fireEvent.click(screen.getByRole('option', { name: option })); });
};

const balance = (v: number) => ({
  period: { year: 2026, quarter: 4, type: 'quarterly' }, billing_entity: 'all', currency: 'x', is_balanced: true, total_liabilities_and_equity: v,
  assets: { current_assets: { cash_and_bank: v, accounts_receivable: v, other_current_assets: v, total: v }, fixed_assets: { gross_fixed_assets: v, accumulated_depreciation: v, net_fixed_assets: v }, total: v },
  liabilities: { current_liabilities: { accounts_payable: v, accrued_expenses: v, deferred_revenue: v, other_current_liabilities: v, total: v }, long_term_liabilities: { long_term_debt: v, other_long_term: v, total: v }, total: v },
  equity: { share_capital: v, additional_paid_in_capital: v, retained_earnings: v, other_equity: v, total: v },
});
const counted = (value: number) => ({ count: 1, value });
const cash = (v: number) => ({
  period: { year: 2026, month: 12, month_name: 'December', type: 'monthly' }, billing_entity: 'all', currency: 'x', net_change_in_cash: v, opening_cash_balance: v, closing_cash_balance: v,
  operating_activities: { cash_from_customers: counted(v), cash_to_suppliers: counted(v), cash_to_employees: { value: v }, other: v, net_cash_from_operations: v },
  investing_activities: { capex_purchases: counted(v), asset_sales: v, other: v, net_cash_from_investing: v },
  financing_activities: { loan_proceeds: v, loan_repayments: v, equity_injections: v, dividends_paid: v, other: v, net_cash_from_financing: v },
});
const profit = (v: number) => ({
  period: { year: 2026, month: 12, month_name: 'December', type: 'monthly' }, billing_entity: 'all', currency: 'x',
  revenue: { new: counted(v), renewal: counted(v), addon: counted(v), churn: counted(v), total: v }, cogs: { categories: [], total: v }, gross_profit: v, gross_margin: 1,
  operating_expenses: { gna: { categories: [], total: v }, sales_marketing: { categories: [], total: v }, total: v }, operating_income: v, operating_margin: 1, net_profit: v, net_margin: 1,
});
const page = (Page: React.FC) => render(<MemoryRouter><Page /></MemoryRouter>);

test.each([
  ['balance sheet', BalanceSheet, balance, (v: number) => ({ quarters: [{ quarter: 'Q4', assets: v, liabilities: v, equity: v }] })],
  ['cash flow', CashFlow, cash, (v: number) => ({ months: [{ month: 12, month_name: 'December', operating: v, investing: v, financing: v, net_change: v, closing_balance: v }] })],
  ['profit and loss', ProfitLoss, profit, (v: number) => [{ month: 12, month_name: 'December', revenue: v, cogs: v, gross_profit: v, operating_expenses: v, net_profit: v, gross_margin: 1, net_margin: 1 }]],
] as [string, React.FC, (v: number) => any, (v: number) => any][])('%s: baht figures never stand under dollars', async (_, Page, statement, trend) => {
  const real = global.fetch;
  const requests = hold(global.fetch = jest.fn());
  const ok = (value: any) => ({ ok: true, json: async () => value });
  try {
    page(Page);
    await requests[0].answer(ok(statement(77000)));
    await requests[1].answer(ok(trend(77000)));
    expect(screen.getAllByText(/77,000/).length).toBeGreaterThan(0);
    expect(screen.getAllByText('chart').length).toBeGreaterThan(0);

    await choose('Currency', 'USD');
    expect(screen.queryByText(/77,000/)).toBeNull(); // while the dollars load
    expect(screen.queryByText('chart')).toBeNull();
    await requests[2].fail();
    expect(screen.queryByText(/77,000/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();

    // The baht answer arrives after the dollar one.
    await choose('Currency', 'THB');
    await choose('Currency', 'USD');
    await requests[4].answer(ok(statement(1000)));
    await requests[3].answer(ok(statement(88000)));
    expect(screen.getAllByText(/1,000/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/88,000/)).toBeNull();

    // A chart that cannot be loaded is left out; the one of the currency before does not stay.
    await requests[5].answer({ ok: false, statusText: 'off' });
    expect(screen.queryByText('chart')).toBeNull();
    expect(screen.getAllByText(/1,000/).length).toBeGreaterThan(0);
  } finally {
    global.fetch = real;
  }
});

test('payables: baht figures never stand under dollars, and a failed load is not "nothing owed"', async () => {
  const report = (v: number) => ({
    as_of_date: '2026-12-25', currency: 'x', billing_entity: 'all', by_vendor: [], by_category: [], expenses: [],
    summary: { total_ap: v, current: v, '1_30': 0, '31_60': 0, '61_90': 0, '90_plus': 0, expense_count: 1 },
  });
  const requests = hold(api.getAPAgingReport);
  page(AccountsPayable);
  await requests[0].answer(report(77000));
  expect(screen.getAllByText(/77,000/).length).toBeGreaterThan(0);
  await choose('Currency', 'USD');
  expect(screen.queryByText(/77,000/)).toBeNull();
  await requests[1].fail();
  expect(screen.queryByText(/77,000/)).toBeNull();
  expect(screen.queryByText('Total AP Outstanding')).toBeNull(); // no "USD 0"
  expect(screen.queryByText('All Current')).toBeNull();
  expect(screen.queryByText('No outstanding expenses found')).toBeNull();

  await choose('Currency', 'THB');
  await choose('Currency', 'USD');
  await requests[3].answer(report(1000));
  await requests[2].answer(report(88000));
  expect(screen.getAllByText(/1,000/).length).toBeGreaterThan(0);
  expect(screen.queryByText(/88,000/)).toBeNull();
});

const stats = (v: number) => ({
  total_companies: 3, active_opportunities: 4, opportunities_value: v, active_contracts: 2, contracts_value: v, overdue_tasks: 0, overdue_invoices: 2,
  pending_renewals: 2, contacted_count: 1, quotation_count: 1, contract_count: 1, won_count: 1, lost_count: 0, monthly_revenue: v, monthly_new_opportunities: 1,
  monthly_closed_deals: 0, win_rate: 100, previous_month_revenue: 0, previous_win_rate: 0, total_overdue_amount: v, pending_renewal_value: v,
  pipeline_stages: {}, revenue_trend: [], new_revenue: v, renewal_revenue: 0, churned_revenue: 0, churned_count: 0, net_revenue: v,
});
const chooseEntity = async (option: RegExp) => {
  const label = screen.queryAllByText('Entity', { selector: 'label' })[0];
  fireEvent.mouseDown(label ? label.parentElement!.querySelector('[role="combobox"]')! : screen.getByRole('combobox', { name: 'Billing entity' }));
  await act(async () => { fireEvent.click(screen.getByRole('option', { name: option })); });
};

test('dashboard: the figures of the company chosen before are never shown under the other one', async () => {
  const requests = hold(api.getDashboardStats);
  page(Dashboard);
  await requests[0].answer(stats(77000));
  expect(screen.getAllByText(/77,000/).length).toBeGreaterThan(0);
  const [first, second] = requests[0].params[0].billing_entity !== 'BMAsia Limited' ? [/THB/, /USD/] : [/USD/, /THB/];
  await chooseEntity(second);
  expect(screen.queryByText(/77,000/)).toBeNull();
  await requests[1].fail();
  expect(screen.queryByText(/77,000/)).toBeNull();
  await chooseEntity(first);
  await chooseEntity(second);
  await requests[3].answer(stats(1000));
  await requests[2].answer(stats(88000));
  expect(screen.getAllByText(/1,000/).length).toBeGreaterThan(0);
  expect(screen.queryByText(/88,000/)).toBeNull();

  // A refresh that fails keeps the figures of the same company and says that it failed.
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Refresh dashboard' })); });
  await requests[4].fail();
  expect(screen.getAllByText(/1,000/).length).toBeGreaterThan(0);
  expect(screen.getByText('Failed to load dashboard data')).toBeInTheDocument();
});

const deal = (name: string, value: number) => ({
  id: name, name, company: 'co-1', company_name: 'Invented Resort', stage: 'Won', expected_value: value, weighted_value: value, probability: 100, service_type: 'soundtrack',
  is_active: true, created_at: '2026-01-01T00:00:00Z', actual_close_date: `${new Date().getFullYear()}-01-15`, deal_kind: 'new',
});

test('sales targets: a late answer for the other company is dropped, and the filters stay after a failure', async () => {
  const requests = hold(api.getOpportunities);
  page(SalesTargets);
  const first = requests[0].params[0].company__billing_entity;
  const [one, other] = first !== 'BMAsia Limited' ? [/THB/, /USD/] : [/USD/, /THB/];
  await requests[0].answer({ results: [deal('A', 77000)], count: 1 });
  await requests[1].answer({ results: [], count: 0 });
  expect(screen.getAllByText(/77,000/).length).toBeGreaterThan(0);
  await chooseEntity(other);
  await chooseEntity(one);
  const [late, now] = requests.slice(2);
  expect(now.params[0].company__billing_entity).toBe(first);
  await now.answer({ results: [deal('B', 1000)], count: 1 });
  await requests[requests.length - 1].answer({ results: [], count: 0 });
  await late.answer({ results: [deal('C', 88000)], count: 1 });
  expect(screen.getAllByText(/1,000/).length).toBeGreaterThan(0);
  expect(screen.queryByText(/88,000/)).toBeNull();
  await chooseEntity(other);
  await requests[requests.length - 1].fail();
  expect(screen.queryByText(/1,000/)).toBeNull();
  await chooseEntity(one); // still possible: the filters are there
});

test('sales targets: a filter changed while the lost deals are loading drops the won deals of the choice before', async () => {
  const requests = hold(api.getOpportunities);
  page(SalesTargets);
  const first = requests[0].params[0].company__billing_entity;
  const other = first !== 'BMAsia Limited' ? /USD/ : /THB/;
  await requests[0].answer({ results: [deal('A', 77000)], count: 1 });
  expect(requests[1].params[0].stage).toBe('Lost'); // still running
  await chooseEntity(other);
  expect(requests[2].params[0]).toMatchObject({ stage: 'Won' });
  expect(requests[2].params[0].company__billing_entity).not.toBe(first);
  await requests[1].answer({ results: [], count: 0 });
  expect(screen.queryByText(/77,000/)).toBeNull();
  expect(screen.queryByText('Total Won Value')).toBeNull(); // still loading, no figures yet
  await requests[2].answer({ results: [deal('B', 1000)], count: 1 });
  await requests[3].answer({ results: [], count: 0 });
  expect(requests).toHaveLength(4);
  expect(screen.getAllByText(/1,000/).length).toBeGreaterThan(0);
  expect(screen.queryByText(/77,000/)).toBeNull();
});

test('sales targets: a past year shows only the deals with a closing date in it', async () => {
  const now = new Date().getFullYear();
  const closed = (name: string, value: string, date: string | null, updated = `${now}-02-02T05:00:00Z`) => ({ ...deal(name, 0), expected_value: value, actual_close_date: date, updated_at: updated });
  const requests = hold(api.getOpportunities);
  page(SalesTargets);
  await choose('Year', String(now - 1));
  const [won, lost] = [() => requests[requests.length - 1], () => requests[requests.length - 1]];
  await won().answer({ results: [
    closed('First of the year', '1000.00', `${now - 1}-01-01`), closed('Last of the year', '2500.00', `${now - 1}-12-31`),
    closed('No date, changed then', '500.00', null, `${now - 1}-03-15T05:00:00Z`),
    closed('Next January', '77000.00', `${now}-01-01`), closed('No date, changed later', '88000.00', null),
  ], count: 5 });
  await lost().answer({ results: [closed('Lost then', '1.00', `${now - 1}-05-05`), closed('Lost later', '1.00', `${now}-05-05`)], count: 2 });
  const month = (name: string) => screen.getByText(name).closest('tr')!.textContent;
  expect(month('Jan')).toMatch(/^Jan1\D*1,000/);
  expect(month('Mar')).toMatch(/^Mar0/); // without a closing date a deal is in no month and no year
  expect(month('Dec')).toMatch(/^Dec1\D*2,500/);
  expect(screen.getAllByText(/3,500$/).length).toBe(2); // the card and the total line
  expect(screen.getByText('66.7%')).toBeInTheDocument(); // two won, one lost
  expect(screen.queryByText(/77,000|88,000/)).toBeNull();
  expect(screen.queryByText('Next January')).toBeNull();
});

test('receivables: baht figures never stand under dollars, and a failed load is not "nothing owed"', async () => {
  const report = (v: number) => ({
    as_of_date: '2026-12-25', currency: 'x', by_company: [],
    summary: { total_ar: v, current: v, '1_30': 0, '31_60': 0, '61_90': 0, '90_plus': 0, invoice_count: 1 },
  });
  const chooseCurrency = async (option: string) => {
    fireEvent.mouseDown(screen.getAllByRole('combobox')[0]);
    await act(async () => { fireEvent.click(screen.getByRole('option', { name: option })); });
  };
  const requests = hold(api.getARAgingReport);
  page(AccountsReceivable);
  await requests[0].answer(report(77000));
  expect(screen.getAllByText(/77,000/).length).toBeGreaterThan(0);
  await chooseCurrency('THB');
  expect(screen.queryByText(/77,000/)).toBeNull();
  await requests[1].fail();
  expect(screen.queryByText(/77,000/)).toBeNull();
  expect(screen.queryByText('Total AR')).toBeNull(); // no "THB 0"
  expect(screen.queryByText('No outstanding invoices found')).toBeNull();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try again' })); });
  await requests[2].answer(report(1000));
  expect(screen.getAllByText(/1,000/).length).toBeGreaterThan(0);
});

test('opportunities: only the answer to the current filters is shown, and none after a failure', async () => {
  const requests = hold(api.getOpportunities);
  render(<MemoryRouter initialEntries={['/x?q=first']}><Opportunities /></MemoryRouter>);
  await chooseStage('All Stages', 'Contacted');
  expect(requests).toHaveLength(2);
  await requests[1].answer({ results: [deal('Second deal', 1000)], count: 1 });
  await requests[0].answer({ results: [deal('First deal', 77000)], count: 1 });
  expect(screen.getAllByText('Second deal').length).toBeGreaterThan(0);
  expect(screen.queryByText('First deal')).toBeNull();
  await chooseStage('Contacted', 'Won');
  await requests[2].fail();
  expect(screen.queryByText('Second deal')).toBeNull();
  expect(screen.getByText('Failed to load opportunities')).toBeInTheDocument();
  expect(screen.queryByText(/No opportunities/i)).toBeNull();
});

test('opportunities: the message of a failed load goes when it is tried again', async () => {
  const requests = hold(api.getOpportunities);
  page(Opportunities);
  await requests[0].fail();
  expect(screen.getByText('Failed to load opportunities')).toBeInTheDocument();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try Again' })); });
  await requests[1].answer({ results: [deal('A deal', 1000)], count: 1 });
  expect(screen.getAllByText('A deal').length).toBeGreaterThan(0);
  expect(screen.queryByText('Failed to load opportunities')).toBeNull();
});

describe('pipeline board', () => {
  const open = async () => {
    const requests = hold(api.getOpportunities);
    page(Opportunities);
    await requests[0].answer({ results: [], count: 0 });
    await act(async () => { fireEvent.click(screen.getByRole('tab', { name: /pipeline/i })); });
    const board = () => requests.filter((r) => r.params[0].page_size === 1000);
    await board()[0].answer({ results: [deal('Dollar deal', 77000)], count: 1 });
    expect(screen.getAllByText('USD 77,000').length).toBeGreaterThan(0);
    return board;
  };
  const noFigures = () => {
    expect(screen.queryByText(/77,000/)).toBeNull();
    expect(screen.queryByText('Dollar deal')).toBeNull();
    expect(screen.queryByText('Total Pipeline Value')).toBeNull(); // no "THB 0" either
  };
  const chooseIn = async (now: string | RegExp, option: string | RegExp) => {
    const text = (box: HTMLElement) => box.textContent || '';
    fireEvent.mouseDown(screen.getAllByRole('combobox').find((box) => (typeof now === 'string' ? text(box) === now : now.test(text(box))))!);
    await act(async () => { fireEvent.click(screen.getByRole('option', { name: option })); });
  };

  test('dollar figures never stand as baht: not while loading, not after a failure', async () => {
    const board = await open();
    await chooseIn(/USD/, /THB/);
    noFigures();
    await board()[1].fail();
    noFigures();
    expect(screen.getByText('Failed to load the pipeline')).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Try Again' })); });
    expect(screen.queryByText('Failed to load the pipeline')).toBeNull();
    await board()[2].answer({ results: [{ ...deal('Baht deal', 1000), effective_currency: 'THB' }], count: 1 });
    expect(screen.getAllByText('THB 1,000').length).toBeGreaterThan(0);
    expect(screen.queryByText('Failed to load the pipeline')).toBeNull();
  });

  test('a late answer for the company before is not shown', async () => {
    const board = await open();
    await chooseIn(/USD/, /THB/);
    await chooseIn(/THB/, /USD/);
    await chooseIn(/USD/, /THB/);
    await board()[3].answer({ results: [{ ...deal('Baht deal', 1000), effective_currency: 'THB' }], count: 1 });
    await board()[2].answer({ results: [deal('Dollar deal', 77000)], count: 1 });
    expect(screen.queryByText(/77,000/)).toBeNull();
    expect(screen.getAllByText('THB 1,000').length).toBeGreaterThan(0);
  });

  test.each([['All Stages', 'Won'], ['All Services', /Beat Breeze/], ['All Markets', 'Thailand'], ['All Kinds', 'Renewal'], ['Partners and Customers', 'Partners Only']] as [string, string | RegExp][])('%s: figures of the filter before are not shown either', async (now, option) => {
    const board = await open();
    await chooseIn(now, option);
    noFigures();
    await board()[1].fail();
    noFigures();
  });

  test('another order keeps the board, and a failed refresh of the same choice says so', async () => {
    const board = await open();
    await chooseIn('Newest First', 'Oldest First');
    expect(screen.getAllByText('USD 77,000').length).toBeGreaterThan(0);
    await board()[1].fail();
    expect(screen.getAllByText('USD 77,000').length).toBeGreaterThan(0);
    expect(screen.getByText('Failed to load the pipeline')).toBeInTheDocument();
  });
});

const row = (name: string) => ({
  ...deal(name, 1), invoice_number: name, quote_number: name, contract_number: name, email: '', contacts: [], line_items: [], currency: 'THB', value: 1, total_value: 1, total_amount: 1,
  stage: 'Contacted', status: 'Draft', issue_date: '2026-01-01', due_date: '2026-01-31', start_date: '2026-01-01', end_date: '2026-12-31', valid_until: '2026-12-31',
});
let address = '';
const Where: React.FC = () => { address = useLocation().search; return null; };

test.each([
  ['getOpportunities', 'deleteOpportunity', Opportunities],
  ['getInvoices', 'deleteInvoice', Invoices],
  ['getQuotes', 'deleteQuote', Quotes],
  ['getContracts', 'deleteContract', Contracts],
  ['getContacts', 'deleteContact', Contacts],
  ['getCompanies', 'deleteCompany', Companies],
] as [string, string, React.FC][])('%s: deleting the only row of the last page shows the page before', async (list, remove, Page) => {
  let count = 51;
  api[remove].mockReset().mockImplementation(async () => { count -= 1; });
  api[list].mockReset().mockImplementation(async (params: any) => {
    const last = Math.ceil(count / 25);
    if (params.page > last) throw Object.assign(new Error('gone'), { response: { status: 404, data: { detail: 'Invalid page.' } } });
    return { results: [row(`Row of page ${params.page}`)], count };
  });
  await act(async () => { render(<MemoryRouter initialEntries={['/x?page=3']}><Where /><Page /></MemoryRouter>); });
  const cell = (await screen.findAllByText('Row of page 3'))[0];
  const buttons = cell.closest('tr')!.querySelectorAll('button');
  await act(async () => { fireEvent.click(buttons[buttons.length - 1]); });
  const item = screen.queryByRole('menuitem', { name: /Delete/ });
  if (item) await act(async () => { fireEvent.click(item); });
  const sure = screen.queryByRole('dialog');
  if (sure) await act(async () => { fireEvent.click(within(sure).getByRole('button', { name: /Delete/ })); });
  expect(api[remove]).toHaveBeenCalledTimes(1);
  expect((await screen.findAllByText('Row of page 2')).length).toBeGreaterThan(0);
  expect(address).toBe('?page=2');
  expect(screen.queryByText(/Failed to load|could not be loaded/)).toBeNull();
});
