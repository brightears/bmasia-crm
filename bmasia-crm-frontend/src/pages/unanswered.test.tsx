// After a send or save without an answer: the warning stays, and nothing offers a plain second try. Invented data only.
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import AIEmailDrafts from './AIEmailDrafts';
import CampaignDetail from './CampaignDetail';
import ContractDetailPage from './ContractDetail';
import Contracts from './Contracts';
import Invoices from './Invoices';
import QuoteDetailPage from './QuoteDetail';
import Quotes from './Quotes';
import WinBack from './WinBack';
import InvoiceDetail from '../components/InvoiceDetail';
import ApiService from '../services/api';
import { NoAnswerError } from '../utils/documentEmail';
import { rememberUnanswered, unansweredSince } from '../utils/unansweredSends';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: 'Admin', is_active: true } }) }));
jest.mock('../components/timeline/CompanyTimeline', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({ __esModule: true, default: new Proxy({} as any, { get: (t, k) => (k in t ? t[k] : () => new Promise(() => {})) }) }));

const api = ApiService as any;
const person = { id: 'c', name: 'Kim Test', email: 'kim@example.com', is_active: true, contact_type: 'Primary', receives_quote_emails: true, receives_invoice_emails: true, receives_contract_emails: true };
const base = { company: 'co-1', company_name: 'Test Resort', currency: 'THB', line_items: [], activities: [], subtotal: 1, tax_amount: 0, discount_amount: 0 };
const invoice = (over: any = {}): any => ({ ...base, id: 'i-1', invoice_number: 'INV-1', receipt_number: '', status: 'Draft', issue_date: '2026-11-01', due_date: '2026-12-01', amount: 1, total_amount: 1, ...over });
const quote: any = { ...base, id: 'q-1', quote_number: 'Q-1', status: 'Draft', quote_type: 'new', total_value: 1, valid_from: '2026-11-01', valid_until: '2026-12-01' };
const contract: any = {
  ...base, id: 'k-1', contract_number: 'K-1', status: 'Draft', value: '1.00', monthly_value: 1, payment_terms: '', billing_frequency: 'Annual', discount_percentage: '0.00',
  outstanding_amount: 0, days_until_expiry: 100, service_locations: [], created_at: '2026-01-01', updated_at: '2026-01-01', contract_type: 'Annual', start_date: '2026-01-01', end_date: '2026-12-31', notes: '',
};
const list = (row: any) => jest.fn().mockResolvedValue({ results: [row], count: 1 });
const unanswered = () => jest.fn().mockRejectedValue(new NoAnswerError());
const at = (path: string, route: string, page: JSX.Element) => render(<MemoryRouter initialEntries={[path]}><Routes><Route path={route} element={page} /></Routes></MemoryRouter>);
const chooseInMenu = async (cell: string, item: string) => {
  const row = (await screen.findAllByText(cell)).map((el) => el.closest('tr')).find(Boolean)!;
  fireEvent.click(Array.from(row.querySelectorAll('button')).pop()!);
  fireEvent.click(await screen.findByText(item));
};
/** The warning is a warning, not a green tick, and it is still there much later. */
const expectLastingWarning = async (text: RegExp) => {
  const alert = (await screen.findByText(text)).closest('[role="alert"]')!;
  expect(alert.className).toMatch(/Warning/);
  act(() => { jest.advanceTimersByTime(20000); });
  expect(screen.getByText(text)).toBeInTheDocument();
  fireEvent.click(within(alert as HTMLElement).getByRole('button', { name: 'Close' }));
  expect(screen.queryByText(text)).toBeNull();
};
const MAYBE = /may or may not have been sent to kim@example.com/;
const sendWithoutAnswer = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  await screen.findByRole('dialog', { name: 'The email may have gone out' });
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'The email may have gone out' })).toBeNull());
};
/** The window opened again: a warning, and "Send anyway" only after the history was checked. */
const expectSendAnyway = async (send: jest.Mock) => {
  const again = await screen.findByRole('button', { name: 'Send anyway' });
  expect(again).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Send Email' })).toBeNull();
  expect(screen.getByText(/earlier send.*got no answer/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'I have checked the email history and want to send it' }));
  send.mockResolvedValue({ message: 'sent successfully to 1 recipient(s)' });
  fireEvent.click(again);
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
};

// The clock of these tests stands still while the machine works: a window's closing time and every wait here are counted
// in test time. On the real clock a slow machine got only two looks at the page before the wait was over.
afterEach(() => { jest.useRealTimers(); });
beforeEach(() => {
  jest.useFakeTimers();
  jest.spyOn(console, 'error').mockImplementation(() => {});
  sessionStorage.clear();
  Object.keys(api).forEach((name) => delete api[name]);
  api.getEmailLogs = jest.fn().mockResolvedValue([]);
  api.getCompany = jest.fn().mockResolvedValue({ contacts: [person] });
});
afterEach(() => jest.restoreAllMocks());

test('quotes list', async () => {
  api.getQuotes = list(quote); api.getQuote = jest.fn().mockResolvedValue(quote); api.sendQuoteEmail = unanswered();
  at('/quotes', '/quotes', <Quotes />);
  await chooseInMenu('Q-1', 'Send Quote');
  await sendWithoutAnswer();
  await expectLastingWarning(MAYBE);
  await chooseInMenu('Q-1', 'Send Quote');
  await expectSendAnyway(api.sendQuoteEmail);
});

test('quote page', async () => {
  api.getQuote = jest.fn().mockResolvedValue(quote); api.sendQuoteEmail = unanswered();
  at('/quotes/q-1', '/quotes/:id', <QuoteDetailPage />);
  fireEvent.click((await screen.findAllByRole('button', { name: 'Send Quote' }))[0]);
  await sendWithoutAnswer();
  await expectLastingWarning(MAYBE);
});

test('contracts list', async () => {
  api.getContracts = list(contract); api.getContract = jest.fn().mockResolvedValue(contract); api.sendContractEmail = unanswered();
  at('/contracts', '/contracts', <Contracts />);
  await chooseInMenu('K-1', 'Send Email');
  await sendWithoutAnswer();
  await expectLastingWarning(MAYBE);
  await chooseInMenu('K-1', 'Send Email');
  await expectSendAnyway(api.sendContractEmail);
});

test('invoices list, which also shows that it is loading and loads once', async () => {
  let answer: (value: any) => void = () => {};
  api.getInvoices = list(invoice()); api.sendInvoiceEmail = unanswered();
  api.getInvoice = jest.fn().mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
  at('/invoices', '/invoices', <Invoices />);
  await chooseInMenu('INV-1', 'Send via Email');
  const loading = await screen.findByRole('menuitem', { name: 'Loading…' });
  expect(loading).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(loading);
  expect(api.getInvoice).toHaveBeenCalledTimes(1);
  await act(async () => { answer(invoice()); });
  await sendWithoutAnswer();
  await expectLastingWarning(MAYBE);
  await chooseInMenu('INV-1', 'Send via Email');
  await act(async () => { answer(invoice()); });
  await expectSendAnyway(api.sendInvoiceEmail);
});

test('invoice window: the warning survives the reload, and the next window knows about it', async () => {
  api.getInvoice = jest.fn().mockImplementation(async () => invoice()); api.sendInvoiceEmail = unanswered();
  render(<InvoiceDetail open invoice={invoice()} onClose={jest.fn()} onInvoiceUpdate={jest.fn()} />);
  const send = () => screen.getByRole('button', { name: 'Send via Email' });
  await waitFor(() => expect(send()).toBeEnabled());
  fireEvent.click(send());
  await sendWithoutAnswer();
  await waitFor(() => expect(send()).toBeEnabled());
  await expectLastingWarning(MAYBE);
  fireEvent.click(send());
  await expectSendAnyway(api.sendInvoiceEmail);
  // It went out with an answer: nothing to warn about any more.
  await waitFor(() => expect(send()).toBeEnabled());
  fireEvent.click(send());
  expect(await screen.findByRole('button', { name: 'Send Email' })).toBeInTheDocument();
});

test.each([
  ['no answer', () => new NoAnswerError(), /payment may be recorded/],
  ['a payment recorded by somebody else', () => ({ response: { status: 409, data: { error: 'This invoice is already marked as paid.', receipt_number: 'REC-9' } } }), /already marked as paid/],
])('payment window, %s: the message stays when the invoice is loaded again', async (_name, error, text) => {
  api.getInvoice = jest.fn().mockImplementation(async () => invoice({ status: 'Sent' }));
  api.markInvoicePaid = jest.fn().mockRejectedValue(error());
  render(<InvoiceDetail open invoice={invoice({ status: 'Sent' })} onClose={jest.fn()} onInvoiceUpdate={jest.fn()} />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Mark as Paid' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Mark as Paid' }));
  fireEvent.change(await screen.findByLabelText('Payment reference'), { target: { value: 'typed ref' } });
  fireEvent.click(screen.getByRole('button', { name: 'Record and email receipt' }));
  await screen.findByText(text);
  await waitFor(() => expect(api.getInvoice).toHaveBeenCalledTimes(2));
  await act(async () => { jest.advanceTimersByTime(50); });
  expect(screen.getByText(text)).toBeInTheDocument();
  expect(screen.getByLabelText('Payment reference')).toHaveValue('typed ref');
  expect(screen.queryByRole('button', { name: /^Record/ })).toBeNull();
});

test('a payment with receipt that got no answer also marks the receipt', async () => {
  const paid = invoice({ status: 'Paid', receipt_number: 'REC-9' });
  api.getInvoice = jest.fn().mockResolvedValueOnce(invoice({ status: 'Sent' })).mockResolvedValue(paid);
  api.markInvoicePaid = unanswered(); api.sendReceiptEmail = jest.fn();
  render(<InvoiceDetail open invoice={invoice({ status: 'Sent' })} onClose={jest.fn()} onInvoiceUpdate={jest.fn()} />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Mark as Paid' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Mark as Paid' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Record and email receipt' }));
  await screen.findByText(/payment may be recorded/);
  const payment = screen.getByRole('dialog', { name: 'Record payment' });
  fireEvent.click(within(payment).getByRole('button', { name: 'Close' }));
  // Until the payment window has finished closing, the invoice window behind it is hidden from everybody, tests included.
  await waitFor(() => expect(payment).not.toBeInTheDocument());
  await waitFor(() => expect(screen.getByRole('button', { name: 'Send Receipt' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Send Receipt' }));
  expect(await screen.findByRole('button', { name: 'Send anyway' })).toBeDisabled();
});

test('a payment that was recorded with its receipt leaves no reminder', async () => {
  rememberUnanswered('receipt', 'i-1');
  const paid = invoice({ status: 'Paid', receipt_number: 'REC-9' });
  api.getInvoice = jest.fn().mockResolvedValueOnce(invoice({ status: 'Sent' })).mockResolvedValue(paid);
  api.markInvoicePaid = jest.fn().mockResolvedValue({ ...paid, receipt_email_status: 'sent' });
  render(<InvoiceDetail open invoice={invoice({ status: 'Sent' })} onClose={jest.fn()} onInvoiceUpdate={jest.fn()} />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Mark as Paid' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Mark as Paid' }));
  const payment = await screen.findByRole('dialog', { name: 'Record payment' });
  fireEvent.click(within(payment).getByRole('button', { name: 'Record and email receipt' }));
  await waitFor(() => expect(payment).not.toBeInTheDocument());
  expect(unansweredSince('receipt', 'i-1')).toBe('');
});

test('campaign', async () => {
  const recipients = [{ id: 'r', contact: 'c', contact_name: 'Kim Test', contact_email: 'kim@example.com', status: 'pending', status_display: 'Pending' }];
  api.getCampaign = jest.fn().mockResolvedValue({ id: 'cm-1', name: 'S', subject: 'Music', campaign_type: 'seasonal', status: 'draft', status_display: 'Draft', target_audience: {}, template: null, recipients, recipients_count: 1, created_at: '2026-03-04T03:00:00Z', total_sent: 0, total_opened: 0, total_clicked: 0, total_bounced: 0, total_unsubscribed: 0, open_rate: 0, click_rate: 0 });
  api.sendCampaign = unanswered();
  at('/campaigns/cm-1', '/campaigns/:id', <CampaignDetail />);
  const open = async () => { fireEvent.click(await screen.findByRole('button', { name: 'Send Now' })); return screen.findByRole('dialog'); };
  fireEvent.click(within(await open()).getByRole('button', { name: 'Send Now' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Close' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await expectLastingWarning(/may have gone out/);
  await open();
  api.sendCampaign.mockResolvedValue({ sent_count: 1 });
  await expectSendAnyway(api.sendCampaign);
});

test('AI draft', async () => {
  api.getAIEmailDrafts = list({ id: 'd-1', status: 'pending_review', subject: 'Hello', body_html: '<p>Hi</p>', contact_name: 'Kim Test', contact_email: 'kim@example.com', sequence_name: 'F', step_number: 1, company_name: 'L', created_at: '2026-12-24T10:00:00Z', expires_at: '2099-12-25T10:00:00Z' });
  api.approveAIEmailDraft = unanswered();
  render(<MemoryRouter><AIEmailDrafts /></MemoryRouter>);
  const ask = async () => {
    fireEvent.click(await screen.findByText('Kim Test'));
    fireEvent.click(await screen.findByRole('button', { name: 'Approve and Send' }));
    return screen.findByRole('dialog', { name: /Send this email to/ });
  };
  fireEvent.click(within(await ask()).getByRole('button', { name: 'Approve and Send' }));
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Review email' })).toBeNull());
  fireEvent.click(await screen.findByRole('button', { name: 'Close' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await expectLastingWarning(/may have gone out/);
  await ask();
  await expectSendAnyway(api.approveAIEmailDraft);
});

test.each([['api', 'Approve and send'], ['session', 'Send now from the CRM']])('win-back email, drafted by %s', async (drafter, button) => {
  api.getWinBackSummary = jest.fn().mockResolvedValue({ drafter, counts: {} });
  api.getWinBackCandidates = list({ id: 'w-1', company_name: 'Test Resort', product: 'beatbreeze', product_display: 'Beat Breeze', churned_on: '2026-09-26', currency: 'THB', zones: 4, contact_name: 'Kim Test', contact_email: 'kim@example.com', status: 'pending_review', status_display: 'To review', draft_subject: 'Hi', draft_body_html: '<p>x</p>' });
  api.approveWinBack = unanswered();
  render(<MemoryRouter><WinBack /></MemoryRouter>);
  const review = async () => fireEvent.click(await screen.findByRole('button', { name: /^Review/ }));
  await review();
  fireEvent.click(await screen.findByRole('button', { name: button }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await expectLastingWarning(/may have gone out/);
  await review();
  if (drafter === 'session') {
    // The same email could go out a second time through Gmail.
    await screen.findByRole('button', { name: 'Send anyway' });
    const gmail = () => screen.getByRole('button', { name: 'Approve for Gmail draft' });
    expect(gmail()).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox', { name: /checked the email history/ }));
    expect(gmail()).toBeEnabled();
    fireEvent.click(screen.getByRole('checkbox', { name: /checked the email history/ }));
  }
  await expectSendAnyway(api.approveWinBack);
});

test('contract page: a save that ends late leaves the form opened since then alone', async () => {
  ['getContractZones', 'getContractDocuments', 'getMasterAgreements'].forEach((name) => { api[name] = jest.fn().mockResolvedValue([]); });
  ['getInvoices', 'getContractTemplates', 'getQuotes'].forEach((name) => { api[name] = jest.fn().mockResolvedValue({ results: [] }); });
  api.getContract = jest.fn().mockImplementation(async () => ({ ...contract }));
  api.getCompaniesSimple = jest.fn().mockResolvedValue([{ id: 'co-1', name: 'Test Resort', country: 'Hong Kong' }]);
  let done: (value: any) => void = () => {};
  api.updateContract = jest.fn().mockImplementation(() => new Promise((resolve) => { done = resolve; }));
  at('/contracts/k-1', '/contracts/:id', <ContractDetailPage />);
  const edit = async () => { fireEvent.click(await screen.findByRole('button', { name: /^Edit/ })); return screen.findByRole('dialog'); };
  const form = await edit();
  fireEvent.click(within(form).getByRole('button', { name: /^Update Contract/ }));
  await waitFor(() => expect(api.updateContract).toHaveBeenCalled());
  fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  const number = within(await edit()).getByDisplayValue('K-1');
  fireEvent.change(number, { target: { value: 'K-1 typed' } });
  await act(async () => { done({ ...contract }); });
  await waitFor(() => expect(api.getContract).toHaveBeenCalledTimes(2));
  expect(screen.getByDisplayValue('K-1 typed')).toBeInTheDocument();
  // The form was filled before that save arrived: the user is told, so that nothing is set back unnoticed.
  expect(screen.getByText(/earlier change to this contract has been saved/)).toBeInTheDocument();
});
