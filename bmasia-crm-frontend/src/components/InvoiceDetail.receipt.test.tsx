import React, { useState } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import InvoiceDetail from './InvoiceDetail';
import ApiService from '../services/api';
import { inTestTime } from '../utils/testTime';

inTestTime();

jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: 'Admin', is_active: true } }) }));
jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({ __esModule: true, default: { getEmailLogs: jest.fn(), getCompany: jest.fn(), sendReceiptEmail: jest.fn(), sendInvoiceEmail: jest.fn(), getInvoice: jest.fn(), previewInvoicePDF: jest.fn() } }));

// Invented data.
const api = ApiService as any;
const paid: any = {
  id: 'inv-1', invoice_number: 'INV-TEST-1', receipt_number: 'REC-TEST-1', company: 'co-1', company_name: 'Test Resort', status: 'Paid', issue_date: '2026-11-01',
  due_date: '2026-12-01', amount: 1000, tax_amount: 70, discount_amount: 0, total_amount: 1070, currency: 'THB', line_items: [], is_overdue: false, days_overdue: 0,
};
const contact = (name: string) => ({ id: name, name, email: `${name}@example.com`, is_active: true, contact_type: 'Billing', receives_invoice_emails: true });

beforeEach(() => {
  api.getEmailLogs.mockReset().mockResolvedValue([]);
  api.getInvoice.mockReset().mockImplementation(async (id: string) => (id === paid.id ? { ...paid } : { ...second }));
  // As from the server: new objects with every answer.
  api.getCompany.mockReset().mockImplementation(async () => ({ contacts: [contact('first'), contact('second')] }));
  // What the server answers when one of two addresses fails: only the number of those that worked (seen on 25 Dec 2026).
  api.sendReceiptEmail.mockReset().mockResolvedValue({ message: 'Receipt sent successfully to 1 recipient(s)', receipt_number: 'REC-TEST-1' });
});

/** A page that loads the invoice again after every change, as a list or a detail page may do. */
const Page: React.FC<{ onUpdate: () => void }> = ({ onUpdate }) => {
  const [invoice, setInvoice] = useState(paid);
  return <InvoiceDetail open invoice={invoice} onClose={jest.fn()} onInvoiceUpdate={() => { onUpdate(); setInvoice({ ...paid }); }} />;
};

test('a receipt that reached only one of two addresses says so until the window is closed', async () => {
  const onUpdate = jest.fn();
  render(<Page onUpdate={onUpdate} />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Send Receipt' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Send Receipt' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  await waitFor(() => expect(api.sendReceiptEmail).toHaveBeenCalledTimes(1));
  expect(api.sendReceiptEmail.mock.calls[0][1].recipients).toEqual(['first@example.com', 'second@example.com']);
  await act(async () => {}); // the answer has arrived
  await act(async () => { jest.advanceTimersByTime(100); }); // whatever reloads has reloaded

  const warning = screen.getByRole('dialog', { name: 'Not everyone got the email' });
  expect(within(warning).getByText(/Receipt sent to only 1 of 2 addresses/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Send Email' })).toBeNull();

  // Closing it is what refreshes the page behind, and the result stays readable there.
  fireEvent.click(within(warning).getByRole('button', { name: 'Close' }));
  await waitFor(() => expect(onUpdate).toHaveBeenCalledTimes(1));
  expect(await screen.findByText(/Receipt sent to only 1 of 2 addresses/)).toBeInTheDocument();
  expect(api.sendReceiptEmail).toHaveBeenCalledTimes(1);
});

// Two customers one after the other. Each hotel has one contact, named after it.
const second = { ...paid, id: 'inv-2', invoice_number: 'INV-TEST-2', receipt_number: 'REC-TEST-2', company: 'co-2', company_name: 'Second Hotel' };
const answers: Record<string, { resolve: (value: any) => void; reject: (error: any) => void }> = {};
const contactsArrive = (company: string, name: string) => act(async () => { answers[company]?.resolve({ contacts: [contact(name)] }); });
const waitForContacts = () => api.getCompany.mockReset().mockImplementation((company: string) => new Promise((resolve, reject) => {
  answers[company] = { resolve, reject };
}));
const detail = (invoice: any, open = true) => <InvoiceDetail open={open} invoice={invoice} onClose={jest.fn()} onInvoiceUpdate={jest.fn()} />;
const pressSendReceipt = async () => {
  await waitFor(() => expect(screen.getByRole('button', { name: 'Send Receipt' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Send Receipt' }));
};
const cannotSendTo = (name: string) => expect(screen.queryByText(new RegExp(`${name}@example.com`))).toBeNull();
const cannotSend = () => {
  const send = screen.queryByRole('button', { name: 'Send Email' });
  if (send) expect(send).toBeDisabled(); // eslint-disable-line jest/no-conditional-expect
  cannotSendTo('first');
};
beforeEach(() => Object.keys(answers).forEach((company) => delete answers[company]));

test('Send Receipt never offers the contacts of the invoice that was open before', async () => {
  const { rerender } = render(detail(paid));
  await act(async () => {});
  rerender(detail(paid, false));
  waitForContacts();
  rerender(detail(second));
  await pressSendReceipt();
  await act(async () => {});
  cannotSend();

  await contactsArrive('co-2', 'second');
  expect((await screen.findAllByRole('checkbox', { name: /second@example.com/ }))[0]).toBeChecked();
  cannotSendTo('first');
  fireEvent.click(screen.getByRole('button', { name: 'Send Email' }));
  await waitFor(() => expect(api.sendReceiptEmail).toHaveBeenCalledTimes(1));
  expect(api.sendReceiptEmail.mock.calls[0]).toEqual(['inv-2', expect.objectContaining({ recipients: ['second@example.com'] })]);
});

test('contacts that arrive late do not replace those of the invoice that is open now', async () => {
  waitForContacts();
  const { rerender } = render(detail(paid));
  await pressSendReceipt();
  rerender(detail(paid, false));
  rerender(detail(second));
  // A window asked for on the first invoice does not open by itself on the second.
  await act(async () => {});
  expect(screen.queryByRole('button', { name: 'Send Email' })).toBeNull();
  await pressSendReceipt();
  await contactsArrive('co-2', 'second');
  await contactsArrive('co-1', 'first');
  expect((await screen.findAllByRole('checkbox', { name: /second@example.com/ }))[0]).toBeChecked();
  cannotSendTo('first');
});

test('when the contacts cannot be loaded, Send Receipt says so and offers nobody', async () => {
  const { rerender } = render(detail(paid));
  await act(async () => {});
  waitForContacts();
  rerender(detail(second));
  await pressSendReceipt();
  await act(async () => { answers['co-2'].reject(new Error('Network Error')); });
  cannotSend();
  expect(screen.getByText(/contacts could not be loaded/)).toBeInTheDocument();
});

test('an email history or a message of the invoice before is not shown under this one', async () => {
  const logs: Record<string, (value: any) => void> = {};
  api.getEmailLogs.mockReset().mockImplementation(({ invoice }: any) => new Promise((resolve) => { logs[invoice] = resolve; }));
  api.sendReceiptEmail.mockResolvedValue({ message: 'Receipt sent successfully to 2 recipient(s)' });
  const { rerender } = render(detail(paid));
  await pressSendReceipt();
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  expect(await screen.findByText(/^Receipt sent to first@example.com/)).toBeInTheDocument();
  rerender(detail(second));
  await act(async () => {
    logs['inv-2']([]);
    logs['inv-1']([{ id: 'log-1', subject: 'Receipt of the first hotel', to_email: 'first@example.com', status: 'sent', created_at: '2026-11-10T00:00:00Z' }]);
  });
  expect(screen.queryByText(/first@example.com|Receipt of the first hotel/)).toBeNull();
});

test('after a send the window shows the invoice as the server has it now', async () => {
  api.getInvoice.mockReset().mockResolvedValue({ ...paid, receipt_sent: true });
  api.sendReceiptEmail.mockResolvedValue({ message: 'Receipt sent successfully to 2 recipient(s)' });
  api.getInvoice.mockResolvedValueOnce({ ...paid });
  render(detail(paid));
  expect(screen.getByText('Not Sent')).toBeInTheDocument();
  await pressSendReceipt();
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  expect(await screen.findByRole('button', { name: 'Resend Receipt' })).toBeEnabled();
  expect(screen.queryByText('Not Sent')).toBeNull();
  expect(screen.getByText(/^Receipt sent to first@example.com/)).toBeInTheDocument();
});

test('a sent draft cannot be sent again while it is being refreshed, nor when that fails', async () => {
  let fail: (error: any) => void = () => {};
  const draft = { ...paid, status: 'Draft', receipt_number: null };
  api.getInvoice.mockReset().mockResolvedValueOnce(draft).mockImplementation(() => new Promise((resolve, reject) => { fail = reject; }));
  api.sendInvoiceEmail.mockReset().mockResolvedValue({ message: 'Invoice sent successfully to 2 recipient(s)' });
  render(detail(draft));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Send via Email' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Send via Email' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  await waitFor(() => expect(api.getInvoice).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Send Email' })).toBeNull());
  const again = () => screen.getByRole('button', { name: 'Send via Email' });
  expect(again()).toBeDisabled();
  await act(async () => { fail(new Error('Network Error')); });
  expect(again()).toBeDisabled();
  expect(screen.getByText(/could not be refreshed/)).toBeInTheDocument();
  expect(screen.getByText(/^Invoice sent to first@example.com/)).toBeInTheDocument();
});

test('a send that finishes for the invoice before leaves the window and the messages of this one alone', async () => {
  let finish: (value: any) => void = () => {};
  api.sendReceiptEmail.mockReset().mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  const { rerender } = render(detail(paid));
  await pressSendReceipt();
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  await waitFor(() => expect(api.sendReceiptEmail).toHaveBeenCalledTimes(1));
  api.getCompany.mockResolvedValue({ contacts: [contact('second')] });
  rerender(detail(second));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Send Receipt', hidden: true })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Send Receipt', hidden: true }));
  await screen.findAllByRole('checkbox', { name: /second@example.com/ });
  await act(async () => { finish({ message: 'Receipt sent successfully to 2 recipient(s)' }); });
  expect(screen.getAllByRole('checkbox', { name: /second@example.com/ })[0]).toBeChecked();
  expect(screen.queryByText(/Receipt sent to/)).toBeNull();
  expect(screen.getByText('Invoice Details - INV-TEST-2')).toBeInTheDocument();
});

test('an invoice moved to another company offers the contacts of the new one', async () => {
  api.getCompany.mockReset().mockImplementation(async (company: string) => ({ contacts: [contact(company === 'co-1' ? 'first' : 'second')] }));
  const { rerender } = render(detail(paid));
  await pressSendReceipt();
  expect((await screen.findAllByRole('checkbox', { name: /first@example.com/ }))[0]).toBeChecked();
  rerender(detail({ ...paid, company: 'co-2', company_name: 'Second Hotel' }));
  expect((await screen.findAllByRole('checkbox', { name: /second@example.com/ }))[0]).toBeChecked();
  cannotSendTo('first');
});

test('the window loads the invoice again when it opens: the row of the list may be old', async () => {
  // The list still says Draft of the first hotel. It was sent, and moved to the second one.
  api.getInvoice.mockReset().mockResolvedValue({ ...paid, company: 'co-2', company_name: 'Second Hotel' });
  api.getCompany.mockReset().mockImplementation(async (company: string) => ({ contacts: [contact(company === 'co-1' ? 'first' : 'second')] }));
  render(detail({ ...paid, status: 'Draft', receipt_number: null }));
  expect(screen.getByRole('button', { name: 'Send via Email' })).toBeDisabled();
  await pressSendReceipt();
  expect((await screen.findAllByRole('checkbox', { name: /second@example.com/ }))[0]).toBeChecked();
  cannotSendTo('first');
  expect(screen.queryByRole('button', { name: 'Send via Email' })).toBeNull();
});

test('after a send whose reload failed, opening the window again never offers the old draft for sending', async () => {
  const draft = { ...paid, status: 'Draft', receipt_number: null };
  api.getInvoice.mockReset().mockResolvedValueOnce(draft).mockRejectedValue(new Error('Network Error'));
  api.sendInvoiceEmail.mockReset().mockResolvedValue({ message: 'Invoice sent successfully to 2 recipient(s)' });
  const { rerender } = render(detail(draft));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Send via Email' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Send via Email' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  expect(await screen.findByText(/could not be refreshed/)).toBeInTheDocument();
  rerender(detail(draft, false));
  rerender(detail(draft));
  expect(await screen.findByText(/could not be refreshed/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Send via Email' })).toBeDisabled();
});

test('a PDF that fails late is not reported on the next invoice', async () => {
  let fail: (error: any) => void = () => {};
  api.previewInvoicePDF.mockReset().mockImplementation(() => new Promise((resolve, reject) => { fail = reject; }));
  const { rerender } = render(detail(paid));
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
  await waitFor(() => expect(api.previewInvoicePDF).toHaveBeenCalled());
  rerender(detail(second));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Preview' })).toBeEnabled());
  await act(async () => { fail(new Error('Network Error')); });
  expect(screen.queryByText(/Failed to preview PDF/)).toBeNull();
});
