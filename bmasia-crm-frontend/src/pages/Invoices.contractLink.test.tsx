// The invoice form as the Invoices page opens it, against a contract list that behaves like the API:
// newest start date first, filtered by company, cut at page_size.
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Invoices from './Invoices';
import ApiService from '../services/api';
import { CompanyOption } from '../types';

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
// The fields of the real answer, pinned on the server by crm_app/tests/test_company_simple_list.py.
const companies: CompanyOption[] = [
  { id: 'co-1', name: 'First Test Resort', country: 'Thailand', billing_entity: 'BMAsia (Thailand) Co., Ltd.' },
  { id: 'co-2', name: 'Second Test Resort', country: '', billing_entity: 'BMAsia Limited' },
];
const contract = (id: string, company: string, over: any = {}) => ({
  id, company, contract_number: id.toUpperCase(), currency: 'THB', value: '1200.00', tax_rate: '7.00', payment_terms: 'Net 60',
  start_date: '2025-01-01', end_date: '2025-12-31', contract_zones: [],
  line_items: [{ product_service: 'Music service', description: `Lines of ${id}`, quantity: 1, unit_price: 1200, tax_rate: 7 }],
  ...over,
});
const contracts = [
  ...Array.from({ length: 150 }, (_, i) => contract(`newer-${i}`, 'co-other', { start_date: '2026-12-01' })),
  contract('ct-stored', 'co-1'),
  contract('ct-second', 'co-1'),
  contract('ct-no-lines', 'co-1', { line_items: [] }),
  contract('ct-no-lines-untaxed', 'co-1', { line_items: [], tax_rate: '0.00' }),
  contract('ct-elsewhere', 'co-2', { tax_rate: '0.00' }),
  contract('ct-no-lines-elsewhere', 'co-2', { line_items: [] }),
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
const later = () => {
  let answer: (value: any) => void = () => {};
  const promise = new Promise((resolve) => { answer = resolve; });
  return { promise, answer };
};
// The answer is on the page when this returns. Without act() React draws it some time later, which on a busy
// machine took longer than the second that waitFor allows, although the form was right.
const arrives = (late: { answer: (value: any) => void }, value: any) => act(async () => { late.answer(value); });
const descriptions = () => screen.queryAllByPlaceholderText(/description/i);
const invoiceNumber = () => screen.getByLabelText(/^Invoice Number/);
const pause = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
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
      'CT-NO-LINES-UNTAXED - THB 1,200',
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

  test('companies that load late do not undo what was typed', async () => {
    const late = later();
    api.getCompaniesSimple.mockImplementation(() => late.promise);
    renderAt();
    fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
    fireEvent.click(within(await screen.findByRole('menu')).getByText('Edit'));
    fireEvent.change(await screen.findByDisplayValue('Agreed line'), { target: { value: 'Typed line' } });
    expect(companyInput()).toHaveValue('');
    await arrives(late, companies);
    expect(companyInput()).toHaveValue('First Test Resort (Thailand)');
    expect(descriptions().map((field) => (field as HTMLInputElement).value)).toEqual(['Typed line']);
    expect((await saved()).line_items).toEqual([expect.objectContaining({ description: 'Typed line', tax_rate: 7 })]);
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
  const url = (id: string, company = 'co-1') => `/invoices?new=true&company=${company}&contract=${id}`;
  const createButton = () => screen.findByRole('button', { name: 'Create Invoice' });
  const create = () => saved('Create Invoice', api.createInvoice);
  const filledIn = () => waitFor(() => expect(invoiceNumber()).toHaveValue('INV-TEST-2'));

  test('takes over a contract that is not among the newest ones', async () => {
    renderAt(url('ct-second'));
    await screen.findByDisplayValue('Lines of ct-second');
    await filledIn();
    expect(await create()).toMatchObject({
      company: 'co-1', contract: 'ct-second', payment_terms: 'Net 60', currency: 'THB',
      service_period_start: '2025-01-01', service_period_end: '2025-12-31',
    });
  });

  // Nothing can be typed before the form is filled in, so a late answer has nothing to overwrite.
  test.each([['contracts', 'getContracts'], ['companies', 'getCompaniesSimple']])(
    'says it is loading while the %s are late, then keeps what is typed', async (_what, call) => {
      const late = later();
      const answer = call === 'getContracts' ? await contractPage({ company: 'co-1' }) : companies;
      api[call].mockImplementation(() => late.promise);
      renderAt(url('ct-second'));
      expect(await createButton()).toBeDisabled();
      await pause();
      expect(screen.getByText('Loading the contract details…')).toBeInTheDocument();
      expect(descriptions()).toHaveLength(0);
      expect(screen.queryByLabelText(/^Invoice Number/)).not.toBeInTheDocument();

      await arrives(late, answer);
      fireEvent.change(await screen.findByDisplayValue('Lines of ct-second'), { target: { value: 'Typed line' } });
      await filledIn();
      fireEvent.change(invoiceNumber(), { target: { value: 'TYPED-1' } });
      await pause();
      expect(await create()).toMatchObject({
        invoice_number: 'TYPED-1', company: 'co-1', contract: 'ct-second', currency: 'THB', payment_terms: 'Net 60',
        service_period_start: '2025-01-01', service_period_end: '2025-12-31',
        line_items: [expect.objectContaining({ description: 'Typed line', unit_price: 1200, tax_rate: 7 })],
      });
    },
  );

  test('a late invoice number does not replace a typed one', async () => {
    const late = later();
    api.getNextInvoiceNumber.mockImplementation(() => late.promise);
    renderAt(url('ct-second'));
    await screen.findByDisplayValue('Lines of ct-second');
    fireEvent.change(invoiceNumber(), { target: { value: 'TYPED-1' } });
    await arrives(late, 'INV-TEST-2');
    await pause();
    expect((await create()).invoice_number).toBe('TYPED-1');
  });

  test.each([
    ['a contract without lines gives its own tax rate', 'ct-no-lines', 'co-1', 7],
    ['also when that is no tax for a company in Thailand', 'ct-no-lines-untaxed', 'co-1', 0],
    ['also when the company has no country', 'ct-no-lines-elsewhere', 'co-2', 7],
    ['a contract line keeps its own tax rate', 'ct-elsewhere', 'co-2', 7],
  ])('%s', async (_what, id, company, taxRate) => {
    renderAt(url(id, company));
    await createButton();
    await waitFor(() => expect(descriptions()).toHaveLength(1));
    await filledIn();
    const payload = await create();
    expect(payload.contract).toBe(id);
    expect(payload.line_items).toEqual([expect.objectContaining({ unit_price: 1200, tax_rate: taxRate })]);
    expect(payload.tax_amount).toBe(12 * taxRate);
  });

  test('keeps the contract when the contract list cannot be loaded', async () => {
    api.getContracts.mockRejectedValue(new Error('offline'));
    renderAt(url('ct-second'));
    expect(await screen.findByText(/contracts could not be loaded/i)).toBeInTheDocument();
    await filledIn();
    fireEvent.change(descriptions()[0], { target: { value: 'Lobby' } });
    expect((await create()).contract).toBe('ct-second');
  });

  test('can be filled in by hand when the companies cannot be loaded', async () => {
    api.getCompaniesSimple.mockRejectedValue(new Error('offline'));
    renderAt(url('ct-second'));
    expect(await screen.findByDisplayValue('Lines of ct-second')).toBeInTheDocument();
    await filledIn();
    expect(await create()).toMatchObject({ company: 'co-1', contract: 'ct-second' });
  });
});

describe('a new invoice for a company in Thailand', () => {
  const create = () => saved('Create Invoice', api.createInvoice);

  test('picked by hand gets 7% and THB', async () => {
    renderAt('/invoices?new=true');
    await waitFor(() => expect(api.getNextInvoiceNumber).toHaveBeenCalled());
    await chooseCompany(/First Test Resort/);
    await waitFor(() => expect(invoiceNumber()).toHaveValue('INV-TEST-2'));
    fireEvent.change(descriptions()[0], { target: { value: 'Lobby' } });
    expect(await create()).toMatchObject({ currency: 'THB', line_items: [expect.objectContaining({ tax_rate: 7 })] });
  });

  test('started from a quote gets 7%, THB and a number, also when the companies load late', async () => {
    const late = later();
    api.getCompaniesSimple.mockImplementation(() => late.promise);
    renderAt('/invoices?new=true&company=co-1&quote=q-1');
    expect(await screen.findByText('Loading the company details…')).toBeInTheDocument();
    await arrives(late, companies);
    await waitFor(() => expect(invoiceNumber()).toHaveValue('INV-TEST-2'));
    fireEvent.change(descriptions()[0], { target: { value: 'Lobby' } });
    expect(await create()).toMatchObject({
      company: 'co-1', contract: null, currency: 'THB', line_items: [expect.objectContaining({ tax_rate: 7 })],
    });
  });
});
