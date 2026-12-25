// Editing an invoice: picking another company clears its contract, and picking the invoice's own company again
// shows what was chosen for it before leaving, as the quote form does for its contact and opportunity.
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
const companies: CompanyOption[] = [
  { id: 'co-1', name: 'First Test Resort', country: 'Thailand', billing_entity: 'BMAsia (Thailand) Co., Ltd.' },
  { id: 'co-2', name: 'Second Test Resort', country: '', billing_entity: 'BMAsia Limited' },
];
const contract = (id: string, company: string) => ({
  id, company, contract_number: id.toUpperCase(), currency: 'THB', value: '1200.00', tax_rate: '7.00', payment_terms: 'Net 60',
  start_date: '2025-01-01', end_date: '2025-12-31', contract_zones: [],
  line_items: [{ product_service: 'Music service', description: `Lines of ${id}`, quantity: 1, unit_price: 1200, tax_rate: 7 }],
});
const contracts = [contract('ct-stored', 'co-1'), contract('ct-second', 'co-1'), contract('ct-elsewhere', 'co-2')];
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
  api.getContracts.mockReset().mockImplementation(async ({ company }: any = {}) => {
    const matching = contracts.filter((c) => !company || c.company === company);
    return { results: matching, count: matching.length };
  });
  api.getNextInvoiceNumber.mockReset().mockResolvedValue('INV-TEST-2');
  api.createInvoice.mockReset().mockResolvedValue({ id: 'new' });
  api.updateInvoice.mockReset().mockResolvedValue({ id: 'inv-1' });
});
afterEach(() => jest.restoreAllMocks());

const renderAt = (url = '/invoices') => render(<MemoryRouter initialEntries={[url]}><Invoices /></MemoryRouter>);
const dialog = () => screen.getByRole('dialog');
// By role, because the list behind the dialog has a company filter too.
const companyInput = () => screen.getByRole('combobox', { name: /^Company/ });
const contractSelect = () =>
  screen.getByText('Contract (Optional)', { selector: 'label' }).parentElement!.querySelector('[role="combobox"]')!;
const openForEditing = async () => {
  renderAt();
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  fireEvent.click(within(await screen.findByRole('menu')).getByText('Edit'));
  await screen.findByRole('button', { name: 'Update Invoice' });
  await waitFor(() => expect(companyInput()).toHaveValue('First Test Resort (Thailand)'));
  await waitFor(() => expect(contractSelect()).toHaveTextContent('CT-STORED - THB 1,200'));
};
const chooseCompany = async (name: RegExp) => {
  fireEvent.mouseDown(companyInput());
  fireEvent.click(await screen.findByRole('option', { name }));
};
const chooseContract = async (name: RegExp) => {
  fireEvent.mouseDown(contractSelect());
  fireEvent.click(await screen.findByRole('option', { name }));
};
const awayAndBack = async () => {
  await chooseCompany(/Second Test Resort/);
  await waitFor(() => expect(contractSelect()).not.toHaveTextContent('CT-'));
  await chooseCompany(/First Test Resort/);
};
const saved = async (button = 'Update Invoice', call = api.updateInvoice) => {
  fireEvent.click(screen.getByRole('button', { name: button }));
  await waitFor(() => expect(call).toHaveBeenCalledTimes(1));
  return call.mock.calls[0][call.mock.calls[0].length - 1];
};

describe('editing an invoice, back on its own company', () => {
  test('the stored contract comes back and is saved', async () => {
    await openForEditing();
    await awayAndBack();
    await waitFor(() => expect(contractSelect()).toHaveTextContent('CT-STORED - THB 1,200'));
    expect(await saved()).toMatchObject({ company: 'co-1', contract: 'ct-stored' });
  });

  test('the contract chosen before leaving comes back', async () => {
    await openForEditing();
    await chooseContract(/CT-SECOND/);
    await awayAndBack();
    await waitFor(() => expect(contractSelect()).toHaveTextContent('CT-SECOND - THB 1,200'));
    expect((await saved()).contract).toBe('ct-second');
  });

  test('"No Contract" chosen before leaving stays', async () => {
    await openForEditing();
    await chooseContract(/No Contract/);
    await awayAndBack();
    await waitFor(() => expect(companyInput()).toHaveValue('First Test Resort (Thailand)'));
    expect(contractSelect()).not.toHaveTextContent('CT-');
    expect((await saved()).contract).toBeNull();
  });

  test('emptying the company and picking it again brings the contract back', async () => {
    await openForEditing();
    fireEvent.click(within(dialog()).getByTitle('Clear'));
    await waitFor(() => expect(companyInput()).toHaveValue(''));
    expect(contractSelect()).not.toHaveTextContent('CT-');
    await chooseCompany(/First Test Resort/);
    await waitFor(() => expect(contractSelect()).toHaveTextContent('CT-STORED'));
    expect((await saved()).contract).toBe('ct-stored');
  });

  test('another company still starts without a contract', async () => {
    await openForEditing();
    await chooseCompany(/Second Test Resort/);
    await waitFor(() => expect(contractSelect()).not.toHaveTextContent('CT-'));
    expect(await saved()).toMatchObject({ company: 'co-2', contract: null });
  });
});

describe('a new invoice', () => {
  test('does not bring a contract back when its first company is picked again', async () => {
    renderAt();
    fireEvent.click(await screen.findByRole('button', { name: /New Invoice/i }));
    await screen.findByRole('button', { name: 'Create Invoice' });
    await chooseCompany(/First Test Resort/);
    await chooseContract(/CT-SECOND/);
    await awayAndBack();
    await waitFor(() => expect(companyInput()).toHaveValue('First Test Resort (Thailand)'));
    expect(contractSelect()).not.toHaveTextContent('CT-');
  });
});
