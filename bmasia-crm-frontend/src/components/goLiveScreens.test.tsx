// What the team sees when sending, cancelling, signing and renewing. Invented data only.
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import CancelInvoiceDialog, { canCancelInvoice } from './CancelInvoiceDialog';
import ContractForm from './ContractForm';
import EmailSendDialog from './EmailSendDialog';
import InvoiceForm from './InvoiceForm';
import MarkSignedDialog from './MarkSignedDialog';
import MarkPaidDialog, { bangkokToday, describeMarkPaidResult } from './MarkPaidDialog';
import OpportunityForm from './OpportunityForm';
import AccountsReceivable from '../pages/AccountsReceivable';
import ApiService from '../services/api';
import { inTestTime } from '../utils/testTime';

inTestTime();
jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: 'Admin' } }) }));
jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getMailSender', 'cancelInvoice', 'updateContract', 'createContract', 'getContracts', 'getCompaniesSimple', 'createInvoice',
    'sendInvoice', 'getNextInvoiceNumber', 'getARAgingReport', 'getQuotes'];
  const calls: Record<string, any> = Object.fromEntries(names.map((name) => [name, jest.fn()]));
  return {
    __esModule: true,
    default: new Proxy(calls, { get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})) }),
  };
});

const api = ApiService as any;
const company: any = { id: 'co-1', name: 'Test Resort', billing_entity: 'BMAsia Limited', country: 'Hong Kong' };
const SHARED = { from_email: 'Shared Office <office@example.test>', own_mailbox: false };
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  ['getMailSender', 'cancelInvoice', 'updateContract', 'createContract', 'getContracts', 'getCompaniesSimple', 'createInvoice', 'sendInvoice',
    'getNextInvoiceNumber', 'getARAgingReport', 'getQuotes'].forEach((name) => api[name].mockReset());
  api.getMailSender.mockResolvedValue(SHARED);
  api.getCompaniesSimple.mockResolvedValue([company]);
  api.getContracts.mockResolvedValue({ results: [] });
  api.getQuotes.mockResolvedValue({ results: [] });
  api.getNextInvoiceNumber.mockResolvedValue('INV-HK-2027-0009');
});
afterEach(() => jest.restoreAllMocks());

describe('the send window', () => {
  const show = (documentType: any, documentNumber: string, invoiceNumber?: string) => render(
    <EmailSendDialog open onClose={jest.fn()} documentType={documentType} documentId="d-1" documentNumber={documentNumber} invoiceNumber={invoiceNumber} companyName="Test Resort"
      contacts={[{ id: 'p-1', name: 'Kim', email: 'kim@example.test', is_active: true, is_primary: true } as any]}
      onSendSuccess={jest.fn()} onSendEmail={jest.fn()} />);

  it('says which shared address the email comes from', async () => {
    show('quote', 'HK-QT27001');
    expect(await screen.findByText(SHARED.from_email)).toBeInTheDocument();
    expect(screen.getByText(/not from you: you have no mailbox set up/)).toBeInTheDocument();
    expect(screen.queryByText(/your configured email account/)).toBeNull();
  });

  it.each(['quote', 'invoice', 'contract', 'receipt'])('says it above the recipients (%s)', async (documentType) => {
    show(documentType, documentType === 'contract' ? 'HK-CT27001' : 'HK270001', 'HK270001');
    const sender = await screen.findByText(SHARED.from_email);
    const before = (other: HTMLElement) => Boolean(sender.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(before(screen.getByText('To *'))).toBe(true);
    expect(before(screen.getAllByLabelText(/Kim/)[0])).toBe(true);
  });

  it('names the own mailbox of a user who has one', async () => {
    api.getMailSender.mockResolvedValue({ from_email: 'sam@example.test', own_mailbox: true });
    show('quote', 'HK-QT27001');
    expect(await screen.findByText(/Sent from your own mailbox/)).toHaveTextContent('sam@example.test');
  });

  it('says so when the address is not known', async () => {
    api.getMailSender.mockRejectedValue(new Error('off'));
    show('quote', 'HK-QT27001');
    expect(await screen.findByText(/sending address could not be loaded/)).toBeInTheDocument();
  });

  it('does not send an invoice with a temporary number, and says what to do', () => {
    show('invoice', 'INV-HK-2027-0001');
    expect(screen.getByText(/needs its QuickBooks number first/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Send Email/ })).toBeNull();
  });

  it('does not send a receipt that names a temporary invoice number', () => {
    show('receipt', 'REC-HK-2027-0001', 'INV-HK-2027-0001');
    expect(screen.getByText(/The invoice of this receipt needs its QuickBooks number first/)).toBeInTheDocument();
    expect(screen.getByText(/INV-HK-2027-0001 is a temporary number/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Send Email/ })).toBeNull();
  });

  it('sends a receipt whose invoice has its QuickBooks number', async () => {
    show('receipt', 'REC-HK-2027-0001', 'HK270001');
    expect(await screen.findByText(SHARED.from_email)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Send Email/ })).toBeInTheDocument();
  });

  it('says that a draft contract gets its real number on sending', async () => {
    show('contract', 'DRAFT-0001');
    expect(screen.getByText(/gets its real number when you send it/)).toBeInTheDocument();
    expect(await screen.findByText(SHARED.from_email)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Send Email/ })).toBeInTheDocument();
  });
});

test('the invoice form sends only after the QuickBooks number is in', async () => {
  const invoice: any = {
    id: 'i-1', invoice_number: 'INV-HK-2027-0001', company: 'co-1', company_name: 'Test Resort', contract: null, status: 'Draft',
    issue_date: '2027-01-02', due_date: '2027-02-01', amount: 100, tax_amount: 0, discount_amount: 0, total_amount: 100, currency: 'USD',
    payment_terms: 'Net 30', line_items: [{ description: 'Music', product_service: 'Music', quantity: 1, unit_price: 100, tax_rate: 0, total: 100 }],
  };
  render(<InvoiceForm open mode="edit" invoice={invoice} companies={[company]} onClose={jest.fn()} onSave={jest.fn()} />);
  const send = await screen.findByLabelText('Send invoice via email after saving');
  expect(send).toBeDisabled();
  expect(screen.getByText(/Temporary number. Replace it with the QuickBooks number/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/^Invoice Number/), { target: { value: 'HK270001' } });
  expect(send).toBeEnabled();
  expect(screen.queryByText(/Temporary number/)).toBeNull();
  fireEvent.click(send);
  expect(await screen.findByText(SHARED.from_email)).toBeInTheDocument();
});

describe('recording a payment', () => {
  const show = (invoice_number: string) => render(<MarkPaidDialog open onClose={jest.fn()} onRecorded={jest.fn()}
    invoice={{ id: 'i-1', invoice_number, company_name: 'Test Resort', total_amount: 100, currency: 'USD', status: 'Sent', issue_date: '2027-01-02' } as any} />);

  it('works with a temporary invoice number, but does not email the receipt and says why', () => {
    show('INV-HK-2027-0001');
    expect(screen.getByRole('button', { name: 'Record without sending' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Record and email receipt' })).toBeDisabled();
    expect(screen.getByText(/The receipt cannot be emailed yet/)).toHaveTextContent('INV-HK-2027-0001 is a temporary number');
  });

  it('offers the receipt email with a QuickBooks number', () => {
    show('HK270001');
    expect(screen.getByRole('button', { name: 'Record and email receipt' })).toBeEnabled();
    expect(screen.queryByText(/The receipt cannot be emailed yet/)).toBeNull();
  });

  it('says afterwards why the receipt was not emailed', () => {
    expect(describeMarkPaidResult({ message: '', receipt_number: 'R-1', paid_date: '2027-01-02', receipt_email_status: 'failed: x',
      receipt_email_refusal: { code: 'number_needed', message: 'x' } })).toMatch(/Payment recorded. Receipt R-1. The receipt was not emailed: .*temporary number/);
  });
});

describe('cancelling an invoice', () => {
  const invoice: any = { id: 'i-1', invoice_number: 'HK270001', company_name: 'Test Resort', total_amount: 108000, currency: 'THB', status: 'Sent' };

  it('is offered for a sent or overdue invoice only', () => {
    const offered = ['Draft', 'Sent', 'Overdue', 'Paid', 'Cancelled', 'Refunded'].filter((status) => canCancelInvoice({ ...invoice, status }));
    expect(offered).toEqual(['Sent', 'Overdue']);
  });

  it('asks first, then cancels', async () => {
    api.cancelInvoice.mockResolvedValue({ status: 'Cancelled' });
    const onCancelled = jest.fn();
    render(<CancelInvoiceDialog invoice={invoice} onClose={jest.fn()} onCancelled={onCancelled} onRefused={jest.fn()} />);
    expect(screen.getByText(/THB 108,000/)).toBeInTheDocument();
    expect(api.cancelInvoice).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel invoice' }));
    await waitFor(() => expect(onCancelled).toHaveBeenCalled());
    expect(api.cancelInvoice).toHaveBeenCalledWith('i-1');
  });

  it('shows the reason when it was paid in the meantime', async () => {
    api.cancelInvoice.mockRejectedValue({ response: { status: 409, data: { error: 'A paid invoice cannot be cancelled.' } } });
    const onRefused = jest.fn();
    render(<CancelInvoiceDialog invoice={invoice} onClose={jest.fn()} onCancelled={jest.fn()} onRefused={onRefused} />);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel invoice' }));
    expect(await screen.findByText('A paid invoice cannot be cancelled.')).toBeInTheDocument();
    expect(onRefused).toHaveBeenCalled();
  });
});

describe('marking a contract as signed', () => {
  const contract: any = { id: 'c-1', contract_number: 'HK-CT27001', status: 'Sent' };
  const show = (onSigned = jest.fn()) => render(<MarkSignedDialog contract={contract} onClose={jest.fn()} onSigned={onSigned} />);

  it('stores the signing date with the status', async () => {
    api.updateContract.mockResolvedValue({});
    const onSigned = jest.fn();
    show(onSigned);
    expect(screen.getByLabelText(/Date signed/)).toHaveValue(bangkokToday());
    fireEvent.change(screen.getByLabelText(/Date signed/), { target: { value: '2026-12-28' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark as signed' }));
    await waitFor(() => expect(onSigned).toHaveBeenCalled());
    expect(api.updateContract).toHaveBeenCalledWith('c-1', { status: 'Active', signed_date: '2026-12-28' });
  });

  it.each(['', '2099-01-01'])('does not accept "%s" as the date', (value) => {
    show();
    fireEvent.change(screen.getByLabelText(/Date signed/), { target: { value } });
    expect(screen.getByRole('button', { name: 'Mark as signed' })).toBeDisabled();
  });
});

describe('the contract form', () => {
  const line = { product_service: 'Custom', description: 'Music', quantity: 1, unit_price: 100, discount_percentage: 0, tax_rate: 0, line_total: 100 };
  const contract = (over: any = {}): any => ({
    id: 'c-2', contract_number: 'DRAFT-0002', company: 'co-1', company_name: 'Test Resort', contract_type: 'Annual', contract_category: 'standard', billing_frequency: 'Annually',
    status: 'Draft', start_date: '2027-01-01', end_date: '2027-12-31', value: 100, currency: 'USD', discount_percentage: 0, line_items: [line],
    service_locations: [], notes: '', ...over,
  });
  const old = contract({ id: 'c-1', contract_number: 'HK-CT26001', start_date: '2026-01-01', end_date: '2026-12-31', status: 'Active' });
  const show = (over: any = {}) => render(<ContractForm open mode="edit" contract={contract(over)} onClose={jest.fn()} onSave={jest.fn()} />);

  it('reads a term from 1 January to 31 December as one year', async () => {
    show();
    expect(await screen.findByText('1 year')).toBeInTheDocument();
  });

  it('ends a changed term on the day before its anniversary', async () => {
    api.updateContract.mockResolvedValue({ id: 'c-2' });
    show();
    fireEvent.mouseDown(await screen.findByText('1 year'));
    fireEvent.click(screen.getByRole('option', { name: '2 years' }));
    fireEvent.click(screen.getByRole('button', { name: /^Update Contract/ }));
    await waitFor(() => expect(api.updateContract).toHaveBeenCalled());
    expect(api.updateContract.mock.calls[0][1]).toMatchObject({ start_date: '2027-01-01', end_date: '2028-12-31', renewed_from: null });
  });

  it('links a renewal to an earlier contract of the same company', async () => {
    api.updateContract.mockResolvedValue({ id: 'c-2' });
    api.getContracts.mockResolvedValue({ results: [old, contract(), { ...old, id: 'c-0', contract_number: 'HK-CT25001', status: 'Cancelled' }] });
    show();
    const select = await screen.findByRole('combobox', { name: /Previous Contract/ });
    await waitFor(() => expect(select).not.toHaveAttribute('aria-disabled', 'true'));
    expect(api.getContracts).toHaveBeenCalledWith(expect.objectContaining({ company: 'co-1' }));
    fireEvent.mouseDown(select);
    const options = within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.textContent);
    expect(options).toEqual(['None, this is not a renewal', 'HK-CT26001 · 1 Jan 2026 to 31 Dec 2026 · Active']);
    fireEvent.click(screen.getByRole('option', { name: /HK-CT26001/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Update Contract/ }));
    await waitFor(() => expect(api.updateContract).toHaveBeenCalled());
    expect(api.updateContract.mock.calls[0][1].renewed_from).toBe('c-1');
  });

  it('leaves out contracts that start later or already have a renewal', async () => {
    api.getContracts.mockResolvedValue({ results: [
      old, contract(), contract({ id: 'c-3', contract_number: 'HK-CT27003', status: 'Active' }),
      contract({ id: 'c-4', contract_number: 'HK-CT28004', start_date: '2028-01-01', end_date: '2028-12-31' }),
      { ...old, id: 'c-5', contract_number: 'HK-CT25005', start_date: '2025-01-01', end_date: '2025-12-31' },
      { ...old, id: 'c-6', contract_number: 'HK-CT26006', status: 'Expired', renewed_from: 'c-5' },
      { ...old, id: 'c-7', contract_number: 'HK-CT26007', status: 'Cancelled', renewed_from: 'c-1' },
    ] });
    show();
    const select = await screen.findByRole('combobox', { name: /Previous Contract/ });
    await waitFor(() => expect(select).not.toHaveAttribute('aria-disabled', 'true'));
    fireEvent.mouseDown(select);
    const options = within(screen.getByRole('listbox')).getAllByRole('option').map((o) => (o.textContent || '').split(' ·')[0]);
    expect(options).toEqual(['None, this is not a renewal', 'HK-CT26001', 'HK-CT26006']);
  });

  it('lists a contract that only has an add-on', async () => {
    const addon = contract({ id: 'c-8', contract_number: 'HK-CT26008', status: 'Active', renewed_from: 'c-1', lifecycle_type: 'addon' });
    api.getContracts.mockResolvedValue({ results: [old, contract(), addon] });
    show();
    const select = await screen.findByRole('combobox', { name: /Previous Contract/ });
    await waitFor(() => expect(select).not.toHaveAttribute('aria-disabled', 'true'));
    fireEvent.mouseDown(select);
    expect(within(screen.getByRole('listbox')).getByRole('option', { name: /HK-CT26001/ })).toBeInTheDocument();
  });

  it('says so when the linked contract does not start earlier', async () => {
    api.getContracts.mockResolvedValue({ results: [{ ...old, start_date: '2027-01-01' }] });
    show({ renewed_from: 'c-1' });
    expect(await screen.findByText(/does not start before the new one/)).toBeInTheDocument();
  });

  it('keeps an existing link when the list does not hold it', async () => {
    api.updateContract.mockResolvedValue({ id: 'c-2' });
    show({ renewed_from: 'c-9', renewed_from_contract_number: 'HK-CT24009' });
    expect(await screen.findByText('HK-CT24009')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Update Contract/ }));
    await waitFor(() => expect(api.updateContract).toHaveBeenCalled());
    expect(api.updateContract.mock.calls[0][1].renewed_from).toBe('c-9');
  });
});

test('an opportunity started from a company is for that company', async () => {
  render(<OpportunityForm open mode="create" opportunity={null} initialCompanyId="co-1" onClose={jest.fn()} onSave={jest.fn()} />);
  await waitFor(() => expect(screen.getByLabelText(/^Company/)).toHaveValue('Test Resort'));
});

test('receivables open on Thai baht for Thailand, and the currency follows the entity', async () => {
  api.getARAgingReport.mockRejectedValue(new Error('off'));
  render(<MemoryRouter><AccountsReceivable /></MemoryRouter>);
  await waitFor(() => expect(api.getARAgingReport).toHaveBeenCalledWith('THB', 'bmasia_th'));
  fireEvent.mouseDown(await screen.findByText('Thailand'));
  fireEvent.click(screen.getByRole('option', { name: 'Hong Kong' }));
  await waitFor(() => expect(api.getARAgingReport).toHaveBeenLastCalledWith('USD', 'bmasia_hk'));
});
