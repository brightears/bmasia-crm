import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import Invoices from './Invoices';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
let mockRole = 'Admin';
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: mockRole, is_active: true } }) }));
jest.mock('../services/authService', () => ({ __esModule: true, default: { getCurrentUser: () => null, isAuthenticated: () => true } }));
jest.mock('../components/InvoiceForm', () => ({
  __esModule: true,
  default: (p: any) => (p.open ? <div role="dialog" aria-label="invoice form">{`company=${p.initialCompanyId} contract=${p.initialContractId}`}</div> : null),
}));
jest.mock('../components/InvoiceDetail', () => ({
  __esModule: true,
  default: (p: any) => (p.open ? <div role="dialog" aria-label="invoice detail">{p.invoice?.invoice_number}</div> : null),
}));
jest.mock('../services/api', () => {
  const calls: Record<string, any> = {
    getInvoices: jest.fn(),
    getCompaniesSimple: () => Promise.resolve([{ id: 'a1b2c3d4-0000-0000-0000-000000000001', name: 'Fixture Resort' }]),
    getContracts: () => Promise.resolve({ results: [], count: 0 }),
  };
  return {
    __esModule: true,
    default: new Proxy(calls, {
      get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})),
    }),
  };
});

const api = ApiService as any;
const CO = 'a1b2c3d4-0000-0000-0000-000000000001';
const invoice = (over: any = {}) => ({
  id: 'i-1',
  invoice_number: 'INV-TEST-1',
  company: CO,
  company_name: 'Fixture Resort',
  total_amount: 108000,
  currency: 'THB',
  issue_date: '2026-11-01',
  due_date: '2026-12-01',
  status: 'Draft',
  is_overdue: false,
  ...over,
});

let lastLocation: any = null;
const Where: React.FC = () => {
  lastLocation = useLocation();
  return null;
};
const renderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <Where />
      <Routes>
        <Route path="/invoices" element={<Invoices />} />
      </Routes>
    </MemoryRouter>
  );

beforeEach(() => {
  api.getInvoices.mockReset();
  api.getInvoices.mockResolvedValue({ results: [invoice()], count: 60 });
});

it('reads search, filters, sort and page from the address', async () => {
  renderAt(`/invoices?q=fixture&status=Sent&company=${CO}&payment=Cash&sort=due_date&page=2&size=50`);
  await waitFor(() => expect(api.getInvoices).toHaveBeenCalled());
  expect(api.getInvoices).toHaveBeenLastCalledWith({
    page: 2,
    page_size: 50,
    search: 'fixture',
    status: 'Sent',
    company: CO,
    payment_method: 'Cash',
    ordering: 'due_date',
  });
});

it('unknown values in the address fall back to the defaults and are not sent', async () => {
  renderAt('/invoices?status=Bogus&company=nope&payment=Gold&sort=secret&size=0');
  await waitFor(() => expect(api.getInvoices).toHaveBeenCalled());
  expect(api.getInvoices).toHaveBeenLastCalledWith({
    page: 1,
    page_size: 25,
    search: undefined,
    status: undefined,
    company: undefined,
    payment_method: undefined,
    ordering: '-issue_date',
  });
});

it('typing a search updates the address and goes back to page 1', async () => {
  renderAt('/invoices?status=Sent&page=3');
  fireEvent.change(await screen.findByPlaceholderText(/search by invoice number/i), { target: { value: 'inv-1' } });
  await waitFor(() => expect(lastLocation.search).toContain('q=inv-1'));
  expect(lastLocation.search).toContain('status=Sent');
  expect(lastLocation.search).not.toContain('page=');
});

it('amounts show in their own currency', async () => {
  api.getInvoices.mockResolvedValue({
    results: [invoice(), invoice({ id: 'i-2', invoice_number: 'INV-TEST-2', total_amount: 580, currency: 'USD' })],
    count: 2,
  });
  renderAt('/invoices');
  // Once in the amount column and once in the line that replaces it on a phone.
  expect(await screen.findAllByText('THB 108,000')).toHaveLength(2);
  expect(screen.getAllByText('USD 580')).toHaveLength(2);
});

it.each([
  ['Draft', {}, ['View Details', 'Edit', 'Download PDF', 'Send via Email', 'Mark as Sent', 'Delete']],
  ['Sent', {}, ['View Details', 'Edit', 'Download PDF', 'Mark as Paid', 'Cancel Invoice', 'Delete']],
  ['Overdue', { is_overdue: true, days_overdue: 5 }, ['View Details', 'Edit', 'Download PDF', 'Mark as Paid', 'Cancel Invoice', 'Delete']],
  ['Paid', { receipt_number: 'R-1' }, ['View Details', 'Edit', 'Download PDF', 'Download Receipt', 'Delete']],
])('the actions menu for a %s invoice', async (status, extra, labels) => {
  api.getInvoices.mockResolvedValue({ results: [invoice({ status, ...(extra as any) })], count: 1 });
  renderAt('/invoices');
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  const menu = await screen.findByRole('menu');
  expect(within(menu).getAllByRole('menuitem').map((m) => m.textContent)).toEqual(labels);
});

it.each([['Finance', true], ['Sales', false]])('%s: Cancel Invoice in the menu is %s', async (role, offered) => {
  mockRole = role as string;
  try {
    api.getInvoices.mockResolvedValue({ results: [invoice({ status: 'Sent' })], count: 1 });
    renderAt('/invoices');
    fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
    expect(within(await screen.findByRole('menu')).queryAllByText('Cancel Invoice')).toHaveLength(offered ? 1 : 0);
  } finally { mockRole = 'Admin'; }
});

it('a row opens the invoice detail', async () => {
  renderAt('/invoices');
  fireEvent.click(await screen.findByText('INV-TEST-1'));
  expect(await screen.findByRole('dialog', { name: 'invoice detail' })).toHaveTextContent('INV-TEST-1');
});

it('a refused delete shows the server\'s reason', async () => {
  const reason = 'INV-TEST-1 cannot be deleted: it is Sent; only a Draft can be deleted.';
  api.deleteInvoice = jest.fn(() => Promise.reject({ response: { status: 409, data: { error: reason } } }));
  jest.spyOn(window, 'confirm').mockReturnValue(true);
  jest.spyOn(console, 'error').mockImplementation(() => {});
  api.getInvoices.mockResolvedValue({ results: [invoice({ status: 'Sent' })], count: 1 });
  renderAt('/invoices');
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  fireEvent.click(within(await screen.findByRole('menu')).getByText('Delete'));
  expect(await screen.findByText(reason)).toBeInTheDocument();
  delete api.deleteInvoice;
  jest.restoreAllMocks();
});

it('?new=true from a contract opens the form pre-filled and keeps the list view', async () => {
  renderAt(`/invoices?status=Sent&new=true&company=${CO}&contract=k-1`);
  expect(await screen.findByRole('dialog', { name: 'invoice form' })).toHaveTextContent(`company=${CO} contract=k-1`);
  await waitFor(() => expect(lastLocation.search).toBe('?status=Sent'));
});

it('an overdue invoice says how many days', async () => {
  api.getInvoices.mockResolvedValue({ results: [invoice({ status: 'Overdue', is_overdue: true, days_overdue: 12 })], count: 1 });
  renderAt('/invoices');
  expect(await screen.findByText('12 days overdue')).toBeInTheDocument();
});

it('"Mark as Paid" opens the record-payment dialog, which offers to record without sending', async () => {
  api.getInvoices.mockResolvedValue({ results: [invoice({ status: 'Sent' })], count: 1 });
  renderAt('/invoices');
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  fireEvent.click(within(await screen.findByRole('menu')).getByText('Mark as Paid'));
  const dialog = await screen.findByRole('dialog', { name: 'Record payment' });
  expect(within(dialog).getByText(/THB 108,000/)).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: 'Record without sending' })).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: 'Record and email receipt' })).toBeInTheDocument();
});

it('"Send via Email" shows the recipients and text first, and sends only after that', async () => {
  api.sendInvoice = jest.fn();
  api.sendInvoiceEmail = jest.fn().mockResolvedValue(undefined);
  // The row says the first company; the invoice was moved since.
  api.getInvoice = jest.fn().mockResolvedValue(invoice({ company: 'co-new', company_name: 'New Owner' }));
  api.getCompany = jest.fn().mockResolvedValue({ contacts: [
    { id: 'ct-1', name: 'Test Payer', email: 'payer@example.com', receives_invoice_emails: true }] });
  renderAt('/invoices');
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  fireEvent.click(within(await screen.findByRole('menu')).getByText('Send via Email'));
  const dialog = await screen.findByRole('dialog', { name: /Send Invoice/ });
  expect(within(dialog).getAllByText(/payer@example.com/).length).toBeGreaterThan(0);
  expect(api.getCompany).toHaveBeenCalledWith('co-new');
  expect(api.sendInvoiceEmail).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: /^Send/ }));
  await waitFor(() => expect(api.sendInvoiceEmail).toHaveBeenCalledTimes(1));
  expect(api.sendInvoiceEmail.mock.calls[0][1]).toMatchObject({ recipients: ['payer@example.com'] });
  expect(api.sendInvoice).not.toHaveBeenCalled();
  ['sendInvoice', 'sendInvoiceEmail', 'getCompany', 'getInvoice'].forEach(name => delete api[name]);
});

it('an old row of an invoice that was sent since opens no send window', async () => {
  api.getInvoice = jest.fn().mockResolvedValue(invoice({ status: 'Sent' }));
  renderAt('/invoices');
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  const before = api.getInvoices.mock.calls.length;
  fireEvent.click(within(await screen.findByRole('menu')).getByText('Send via Email'));
  expect(await screen.findByText(/INV-TEST-1 is Sent by now, so nothing was sent/)).toBeInTheDocument();
  expect(screen.queryByRole('dialog', { name: /Send Invoice/ })).toBeNull();
  await waitFor(() => expect(api.getInvoices.mock.calls.length).toBeGreaterThan(before));
  delete api.getInvoice;
});

it('a paid invoice without a receipt offers "Issue Receipt"', async () => {
  api.getInvoices.mockResolvedValue({ results: [invoice({ status: 'Paid', receipt_number: null })], count: 1 });
  renderAt('/invoices');
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  fireEvent.click(within(await screen.findByRole('menu')).getByText('Issue Receipt'));
  expect(await screen.findByRole('dialog', { name: 'Issue receipt' })).toBeInTheDocument();
});

it('after a 409 from "Mark as Paid" the list is loaded again', async () => {
  api.markInvoicePaid = jest.fn(() => Promise.reject({ response: { status: 409, data: { error: 'Already paid.' } } }));
  api.getInvoices.mockResolvedValue({ results: [invoice({ status: 'Sent' })], count: 1 });
  renderAt('/invoices');
  fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
  fireEvent.click(within(await screen.findByRole('menu')).getByText('Mark as Paid'));
  const dialog = await screen.findByRole('dialog', { name: 'Record payment' });
  const loadsBefore = api.getInvoices.mock.calls.length;
  fireEvent.click(within(dialog).getByRole('button', { name: 'Record without sending' }));
  await waitFor(() => expect(api.getInvoices.mock.calls.length).toBeGreaterThan(loadsBefore));
  expect(await within(dialog).findByText(/Already paid\. Nothing was changed or sent\./)).toBeInTheDocument();
  delete api.markInvoicePaid;
});

describe('payment actions follow the role table', () => {
  afterEach(() => { mockRole = 'Admin'; });

  it.each([
    ['Admin', true],
    ['Finance', true],
    ['Sales', false],
  ])('%s: QuickBooks export and Mark as Paid shown = %s', async (role, shown) => {
    mockRole = role as string;
    api.getInvoices.mockResolvedValue({ results: [invoice({ status: 'Sent' })], count: 1 });
    renderAt('/invoices');
    fireEvent.click(await screen.findByRole('button', { name: /more actions for invoice INV-TEST-1/i }));
    const labels = within(await screen.findByRole('menu')).getAllByRole('menuitem').map((m) => m.textContent);
    expect(labels.includes('Mark as Paid')).toBe(shown);
    expect(labels).toContain('Download PDF');
    expect(Boolean(screen.queryByRole('button', { name: 'Export to QuickBooks', hidden: true }))).toBe(shown);
  });
});
