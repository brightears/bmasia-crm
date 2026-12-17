// The invoice form as the Invoices page opens it, against a contract list that behaves like the API:
// newest start date first, filtered by company, cut at page_size.
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Invoices from './Invoices';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: 'Admin', is_active: true } }) }));
jest.mock('../services/authService', () => ({ __esModule: true, default: { getCurrentUser: () => null, isAuthenticated: () => true } }));
jest.mock('../components/InvoiceDetail', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const calls: Record<string, any> = {
    getInvoices: jest.fn(),
    getCompaniesSimple: jest.fn(),
    getContracts: jest.fn(),
    getNextInvoiceNumber: jest.fn(),
    createInvoice: jest.fn(),
    updateInvoice: jest.fn(),
  };
  return {
    __esModule: true,
    default: new Proxy(calls, {
      get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})),
    }),
  };
});

const api = ApiService as any;
const never = () => new Promise(() => {});
const companies = [
  { id: 'co-1', name: 'First Test Resort', country: 'Thailand', billing_entity: 'BMAsia (Thailand) Co., Ltd.' },
  { id: 'co-2', name: 'Second Test Resort', country: 'Hong Kong', billing_entity: 'BMAsia Limited' },
];
const contract = (id: string, company: string, over: any = {}) => ({
  id, company, contract_number: id.toUpperCase(), currency: 'THB', value: 1200, payment_terms: 'Net 60',
  start_date: '2025-01-01', end_date: '2025-12-31', contract_zones: [],
  line_items: [{ product_service: 'Music service', description: `Lines of ${id}`, quantity: 1, unit_price: 1200, tax_rate: 7 }],
  ...over,
});
const contracts = [
  ...Array.from({ length: 150 }, (_, i) => contract(`newer-${i}`, 'co-other', { start_date: '2026-12-01' })),
  contract('ct-stored', 'co-1'),
  contract('ct-second', 'co-1'),
  contract('ct-no-lines', 'co-1', { line_items: [] }),
  contract('ct-elsewhere', 'co-2'),
];
const contractPage = async ({ company, page_size = 20 }: any = {}) => {
  const matching = contracts.filter((c) => !company || c.company === company);
  return { results: matching.slice(0, page_size), count: matching.length };
};
const invoice = {
  id: 'inv-1', invoice_number: 'INV-TEST-1', company: 'co-1', company_name: 'First Test Resort',
  contract: 'ct-stored', contract_number: 'CT-STORED', status: 'Draft', is_overdue: false,
  issue_date: '2026-11-01', due_date: '2026-11-17', payment_terms: 'Net 30', currency: 'THB', billing_entity: '',
  total_amount: 535, discount_amount: 0,
  line_items: [{ product_service: 'Music service', description: 'Agreed line', quantity: 1, unit_price: 500, tax_rate: 7, total: 535 }],
};

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  api.getInvoices.mockReset().mockResolvedValue({ results: [invoice], count: 1 });
  api.getCompaniesSimple.mockReset().mockResolvedValue(companies);
  api.getContracts.mockReset().mockImplementation(contractPage);
  api.getNextInvoiceNumber.mockReset().mockResolvedValue('INV-TEST-2');
  api.createInvoice.mockReset().mockResolvedValue({ id: 'new' });
  api.updateInvoice.mockReset().mockResolvedValue({ id: 'inv-1' });
});
afterEach(() => jest.restoreAllMocks());

const renderAt = (url = '/invoices') => render(<MemoryRouter initialEntries={[url]}><Invoices /></MemoryRouter>);
// By role, because the list behind the dialog has a company filter too.
const companyInput = () => screen.getByRole('combobox', { name: /^Company/ });
const openForEditing = async () => {
  renderAt();
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  fireEvent.click(within(await screen.findByRole('menu')).getByText('Edit'));
  await screen.findByRole('button', { name: 'Update Invoice' });
  await waitFor(() => expect(companyInput()).toHaveValue('First Test Resort (Thailand)'));
};
const settle = () => waitFor(() => expect(api.getContracts).toHaveBeenCalled());
const contractSelect = () =>
  screen.getByText('Contract (Optional)', { selector: 'label' }).parentElement!.querySelector('[role="combobox"]')!;
const openContracts = () => fireEvent.mouseDown(contractSelect());
const chooseContract = async (name: RegExp) => {
  openContracts();
  fireEvent.click(await screen.findByRole('option', { name }));
};
const chooseCompany = async (name: RegExp) => {
  fireEvent.mouseDown(companyInput());
  fireEvent.click(await screen.findByRole('option', { name }));
};
const saved = async (button = 'Update Invoice', call = api.updateInvoice) => {
  fireEvent.click(screen.getByRole('button', { name: button }));
  await waitFor(() => expect(call).toHaveBeenCalledTimes(1));
  return call.mock.calls[0][call.mock.calls[0].length - 1];
};

describe('editing an invoice that has a contract', () => {
  test('a contract that is not among the newest ones is shown and survives an unchanged save', async () => {
    await openForEditing();
    await waitFor(() => expect(contractSelect()).toHaveTextContent('CT-STORED - THB 1,200'));
    const payload = await saved();
    expect(payload).toMatchObject({ contract: 'ct-stored', payment_terms: 'Net 30', due_date: '2026-11-17' });
    expect(payload.line_items).toEqual([expect.objectContaining({ description: 'Agreed line', unit_price: 500 })]);
  });

  test('the contract is shown and kept while the contract list is still loading', async () => {
    api.getContracts.mockImplementation(never);
    await openForEditing();
    await settle();
    expect(contractSelect()).toHaveTextContent('CT-STORED');
    expect((await saved()).contract).toBe('ct-stored');
  });

  test('the contract is shown and kept when the contract list cannot be loaded', async () => {
    api.getContracts.mockRejectedValue(new Error('offline'));
    await openForEditing();
    expect(await screen.findByText(/contracts could not be loaded/i)).toBeInTheDocument();
    expect(contractSelect()).toHaveTextContent('CT-STORED');
    expect((await saved()).contract).toBe('ct-stored');
  });

  test('every contract of the company can be chosen, and no other', async () => {
    await openForEditing();
    await chooseContract(/CT-SECOND/);
    openContracts();
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'No Contract (Standalone Invoice)', 'CT-STORED - THB 1,200', 'CT-SECOND - THB 1,200', 'CT-NO-LINES - THB 1,200',
    ]);
    fireEvent.click(screen.getByRole('option', { name: /CT-SECOND/ }));
    expect((await saved()).contract).toBe('ct-second');
  });

  test('"No Contract" removes the link', async () => {
    await openForEditing();
    await chooseContract(/No Contract/);
    expect((await saved()).contract).toBeNull();
  });

  test('picking another company clears the contract and offers that company\'s contracts', async () => {
    await openForEditing();
    await chooseCompany(/Second Test Resort/);
    openContracts();
    expect(await screen.findByRole('option', { name: /CT-ELSEWHERE/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /CT-STORED/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('option', { name: /No Contract/ }));
    expect(await saved()).toMatchObject({ company: 'co-2', contract: null });
  });

  test('a late answer for the previous company does not replace the list', async () => {
    let answerFirst: (page: any) => void = () => {};
    api.getContracts.mockImplementation((params: any) =>
      (params?.company === 'co-2' ? contractPage(params) : new Promise((resolve) => { answerFirst = resolve; })));
    await openForEditing();
    await chooseCompany(/Second Test Resort/);
    openContracts();
    await screen.findByRole('option', { name: /CT-ELSEWHERE/ });
    answerFirst(await contractPage({ company: 'co-1' }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByRole('option', { name: /CT-ELSEWHERE/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /CT-SECOND/ })).not.toBeInTheDocument();
  });
});

describe('a new invoice started from a contract', () => {
  const url = (id: string) => `/invoices?new=true&company=co-1&contract=${id}`;
  const createButton = () => screen.findByRole('button', { name: 'Create Invoice' });

  test('takes over a contract that is not among the newest ones', async () => {
    renderAt(url('ct-second'));
    await createButton();
    await screen.findByDisplayValue('Lines of ct-second');
    await waitFor(() => expect(screen.getByLabelText(/^Invoice Number/)).toHaveValue('INV-TEST-2'));
    expect(await saved('Create Invoice', api.createInvoice)).toMatchObject({
      company: 'co-1', contract: 'ct-second', payment_terms: 'Net 60', currency: 'THB',
      service_period_start: '2025-01-01', service_period_end: '2025-12-31',
    });
  });

  test('uses the tax rate of the company\'s country also when the companies load last', async () => {
    let answer: (list: any) => void = () => {};
    api.getCompaniesSimple.mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
    renderAt(url('ct-no-lines'));
    await createButton();
    await new Promise((resolve) => setTimeout(resolve, 150));
    answer(companies);
    await screen.findByDisplayValue(/CT-NO-LINES/);
    await waitFor(() => expect(screen.getByLabelText(/^Invoice Number/)).toHaveValue('INV-TEST-2'));
    const payload = await saved('Create Invoice', api.createInvoice);
    expect(payload.contract).toBe('ct-no-lines');
    expect(payload.line_items).toEqual([expect.objectContaining({ unit_price: 1200, tax_rate: 7 })]);
  });

  test('keeps the contract when the contract list cannot be loaded', async () => {
    api.getContracts.mockRejectedValue(new Error('offline'));
    renderAt(url('ct-second'));
    await createButton();
    await waitFor(() => expect(companyInput()).toHaveValue('First Test Resort (Thailand)'));
    fireEvent.change(screen.getByLabelText(/^Invoice Number/), { target: { value: 'INV-TEST-9' } });
    fireEvent.change(screen.getAllByPlaceholderText(/description/i)[0], { target: { value: 'Lobby' } });
    expect((await saved('Create Invoice', api.createInvoice)).contract).toBe('ct-second');
  });
});
