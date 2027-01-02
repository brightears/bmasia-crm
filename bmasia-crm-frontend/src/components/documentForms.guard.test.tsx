import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ApiService from '../services/api';
import ContractForm from './ContractForm';
import InvoiceForm from './InvoiceForm';
import QuoteForm from './QuoteForm';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const fns: Record<string, jest.Mock> = {};
  return { __esModule: true, default: new Proxy(fns, { get: (target, name: string) => (target[name] = target[name] || jest.fn()) }) };
});

// Invented data.
const api = ApiService as any;
const company: any = { id: 'co-1', name: 'Test Resort', billing_entity: 'BMAsia Limited', country: 'Hong Kong' };
const line = { product_service: 'Music service', description: 'Lobby', quantity: 1, unit_price: 100, discount_percentage: 0, tax_rate: 0 };
const contract: any = {
  id: 'ct-1', company: 'co-1', company_name: 'Test Resort', contract_number: 'TEST-1', contract_type: 'Annual', status: 'Active', start_date: '2027-01-01',
  end_date: '2026-12-31', value: 100, discount_percentage: 0, tax_rate: 0, currency: 'USD', payment_terms: 'Net 30', line_items: [line], service_locations: [], contract_zones: [],
};
const quote: any = {
  id: 'q-1', quote_number: 'TEST-Q', company: 'co-1', status: 'Draft', quote_type: 'new', valid_from: '2026-12-01', valid_until: '2026-11-01', currency: 'USD',
  terms_conditions: '', line_items: [{ ...line, line_total: 100 }],
};
const invoice: any = {
  id: 'inv-1', invoice_number: 'TEST-INV', company: 'co-1', contract: null, status: 'Draft', issue_date: '2026-12-31', due_date: '2026-11-01', discount_amount: 0,
  currency: 'USD', billing_entity: '', payment_terms: 'Net 30', line_items: [{ ...line, total: 100 }],
};
const onClose = jest.fn();
const forms: [string, React.ReactElement, RegExp, string, RegExp][] = [
  ['contract', <ContractForm open mode="edit" contract={contract} onClose={onClose} onSave={jest.fn()} />, /^Update Contract/, 'updateContract', /end date is before the start date/],
  ['quote', <QuoteForm open mode="edit" quote={quote} companies={[company]} onClose={onClose} onSave={jest.fn()} />, /^Update Quote/, 'updateQuote', /ends before it starts/],
  ['invoice', <InvoiceForm open mode="edit" invoice={invoice} companies={[company]} onClose={onClose} onSave={jest.fn()} />, /^Update Invoice/, 'updateInvoice', /due date is before the issue date/],
];

beforeAll(() => { Element.prototype.scrollTo = jest.fn() as any; });
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  onClose.mockReset();
  ['getMasterAgreements', 'getZonesByCompany', 'getContractDocuments'].forEach((name) => api[name].mockResolvedValue([]));
  ['getContractTemplates', 'getQuotes', 'getUsers', 'getContacts', 'getOpportunities'].forEach((name) => api[name].mockResolvedValue({ results: [] }));
  api.getCompaniesSimple.mockResolvedValue([company]);
  api.getContracts.mockResolvedValue({ results: [contract] });
  ['updateContract', 'updateQuote', 'updateInvoice'].forEach((name) => api[name].mockReset().mockResolvedValue({ id: 'x' }));
});

test.each(forms)('a %s whose dates run backwards is not saved', async (_name, form, button, method, words) => {
  render(<MemoryRouter>{form}</MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: button }));
  expect(await screen.findByText(words)).toBeInTheDocument();
  expect(api[method]).not.toHaveBeenCalled();
});

test('a contract that starts in the year 6 is not saved', async () => {
  render(<MemoryRouter><ContractForm open mode="edit" contract={{ ...contract, end_date: '2027-12-31' }} onClose={onClose} onSave={jest.fn()} /></MemoryRouter>);
  const button = await screen.findByRole('button', { name: /^Update Contract/ });
  fireEvent.change(screen.getByRole('group', { name: /^Start Date/ }).parentElement!.querySelector('input')!, { target: { value: '12 Mar 0006' } });
  fireEvent.click(button);
  expect(await screen.findByText(/one is incomplete or has a wrong year/)).toBeInTheDocument();
  expect(api.updateContract).not.toHaveBeenCalled();
});

test.each(forms)('a changed %s form asks before it closes, an unchanged one does not', async (_name, form) => {
  render(<MemoryRouter>{form}</MemoryRouter>);
  const cancel = await screen.findByRole('button', { name: 'Cancel' });
  fireEvent.click(cancel);
  expect(onClose).toHaveBeenCalledTimes(1);

  const amount = document.querySelector('input[type="number"]')!;
  fireEvent.change(amount, { target: { value: '7' } });
  fireEvent.click(cancel);
  const question = await screen.findByRole('dialog', { name: 'Discard your changes?' });
  expect(onClose).toHaveBeenCalledTimes(1);
  fireEvent.click(within(question).getByRole('button', { name: 'Discard' }));
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(2));
});
