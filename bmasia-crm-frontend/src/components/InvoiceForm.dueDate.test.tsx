import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import InvoiceForm from './InvoiceForm';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => ({
  __esModule: true,
  default: {
    createInvoice: jest.fn(),
    updateInvoice: jest.fn(),
    getNextInvoiceNumber: jest.fn(),
    getContracts: jest.fn(),
  },
}));

const api = ApiService as any;
const companies: any[] = [
  { id: 'co-1', name: 'Due Date Test Resort', billing_entity: 'BMAsia Limited', country: 'Hong Kong' },
];
const contract = (id: string, paymentTerms: string): any => ({
  id, company: 'co-1', contract_number: id, currency: 'USD', value: 100, payment_terms: paymentTerms,
  line_items: [{ product_service: 'Music service', description: 'Lobby', quantity: 1, unit_price: 100, tax_rate: 0 }],
});
const contracts = [contract('CT-NET-30', 'Net 30'), contract('CT-NET-45', 'Net 45')];

// Net 30 from the issue date would be 1 December; the stored due date was agreed separately.
const storedInvoice: any = {
  id: 'inv-1',
  invoice_number: 'INV-TEST-0001',
  company: 'co-1',
  contract: null,
  status: 'Draft',
  issue_date: '2026-11-01',
  due_date: '2026-12-31',
  discount_amount: 0,
  currency: 'USD',
  billing_entity: '',
  payment_terms: 'Net 30',
  line_items: [{ description: 'Lobby', product_service: 'Music service', quantity: 1, unit_price: 100,
    tax_rate: 0, total: 100 }],
};

const form = (props: any = {}) => (
  <InvoiceForm open mode="edit" invoice={storedInvoice} companies={companies}
    onClose={jest.fn()} onSave={jest.fn()} {...props} />
);

beforeEach(() => {
  api.createInvoice.mockReset().mockResolvedValue({ id: 'new' });
  api.updateInvoice.mockReset().mockResolvedValue({ id: 'inv-1' });
  api.getNextInvoiceNumber.mockReset().mockResolvedValue('INV-TEST-0002');
  api.getContracts.mockReset().mockResolvedValue({ results: contracts });
});

const dateInput = (label: string) =>
  screen.getByRole('group', { name: new RegExp(`^${label}`) }).parentElement!.querySelector('input')!;
const typeDate = (label: string, value: string) => fireEvent.change(dateInput(label), { target: { value } });

// Opens the first select that currently shows `current` and picks an option from it.
const choose = async (current: string | RegExp, option: string | RegExp) => {
  fireEvent.mouseDown(screen.getAllByText(current, { selector: 'div[role="combobox"]' })[0]);
  fireEvent.click(await screen.findByRole('option', { name: option }));
};

const savedInvoice = async (button = 'Update Invoice', call = api.updateInvoice) => {
  fireEvent.click(await screen.findByRole('button', { name: button }));
  await waitFor(() => expect(call).toHaveBeenCalledTimes(1));
  return call.mock.calls[0][call.mock.calls[0].length - 1];
};

const addDays = (isoDate: string, days: number) => {
  const date = new Date(`${isoDate}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().split('T')[0];
};

describe('editing an invoice', () => {
  test('opening and saving unchanged keeps the stored dates', async () => {
    render(form());
    expect(await savedInvoice()).toMatchObject({
      issue_date: '2026-11-01', due_date: '2026-12-31', payment_terms: 'Net 30',
    });
  });

  test.each(['', 'Due on Receipt', 'Custom', '50% upfront'])(
    'stored terms "%s" keep the stored due date', async (paymentTerms) => {
      render(form({ invoice: { ...storedInvoice, payment_terms: paymentTerms } }));
      expect((await savedInvoice()).due_date).toBe('2026-12-31');
    },
  );

  test('the stored due date is kept when the open form moves on to another invoice', async () => {
    const { rerender } = render(form());
    const other = { ...storedInvoice, id: 'inv-2', issue_date: '2026-10-05', due_date: '2026-10-20', payment_terms: 'Net 45' };
    rerender(form({ open: false, invoice: null }));
    rerender(form({ invoice: other }));
    expect((await savedInvoice()).due_date).toBe('2026-10-20');
  });

  test('changing the payment terms recalculates the due date', async () => {
    render(form());
    await choose('Net 30 days', 'Net 45 days');
    expect(await savedInvoice()).toMatchObject({ payment_terms: 'Net 45', due_date: '2026-12-16' });
  });

  test('changing the issue date recalculates the due date', async () => {
    render(form());
    typeDate('Issue Date', '11/05/2026');
    expect(await savedInvoice()).toMatchObject({ issue_date: '2026-11-05', due_date: '2026-12-05' });
  });

  test('"Custom" terms leave the due date alone, also when the issue date changes', async () => {
    render(form());
    await choose('Net 30 days', 'Custom');
    typeDate('Issue Date', '11/05/2026');
    expect(await savedInvoice()).toMatchObject({
      payment_terms: 'Custom', issue_date: '2026-11-05', due_date: '2026-12-31',
    });
  });

  test('a due date typed by hand survives unrelated changes', async () => {
    render(form());
    typeDate('Due Date', '12/24/2026');
    fireEvent.change(screen.getByLabelText('Property Name'), { target: { value: 'Beach wing' } });
    typeDate('Service Period Start', '11/01/2026');
    await choose('USD', 'THB');
    expect(await savedInvoice()).toMatchObject({
      property_name: 'Beach wing', currency: 'THB', due_date: '2026-12-24',
    });
  });

  test('choosing a contract recalculates the due date only when it brings other payment terms', async () => {
    render(form());
    await choose(/^\W*$/, /CT-NET-30/); // the contract select is the first empty one
    expect(dateInput('Due Date')).toHaveValue('12/31/2026');
    await choose(/CT-NET-30/, /CT-NET-45/);
    expect(await savedInvoice()).toMatchObject({
      contract: 'CT-NET-45', payment_terms: 'Net 45', due_date: '2026-12-16',
    });
  });
});

describe('a new invoice', () => {
  const newForm = (props: any = {}) => form({ mode: 'create', invoice: null, initialCompanyId: 'co-1', ...props });
  const fillLineAndNumber = async () => {
    await waitFor(() => expect(screen.getByLabelText(/^Invoice Number/)).toHaveValue('INV-TEST-0002'));
    fireEvent.change(screen.getAllByPlaceholderText(/description/i)[0], { target: { value: 'Lobby' } });
  };

  test('starts with a due date 30 days after the issue date', async () => {
    render(newForm());
    await fillLineAndNumber();
    const saved = await savedInvoice('Create Invoice', api.createInvoice);
    expect(saved.payment_terms).toBe('Net 30');
    expect(saved.due_date).toBe(addDays(saved.issue_date, 30));
  });

  test('follows the terms and issue date, also after an invoice was edited in the same form', async () => {
    const { rerender } = render(form({ invoice: { ...storedInvoice, payment_terms: 'Custom' } }));
    rerender(form({ open: false, invoice: null }));
    rerender(newForm());
    await fillLineAndNumber();
    typeDate('Issue Date', '11/05/2026');
    await choose('Net 30 days', 'Net 60 days');
    const saved = await savedInvoice('Create Invoice', api.createInvoice);
    expect(saved.due_date).toBe(addDays(saved.issue_date, 60));
  });

  test('takes the payment terms of the contract it is started from', async () => {
    render(newForm({ initialContractId: 'CT-NET-45' }));
    await screen.findByText('Net 45 days');
    const saved = await savedInvoice('Create Invoice', api.createInvoice);
    expect(saved.due_date).toBe(addDays(saved.issue_date, 45));
  });
});
