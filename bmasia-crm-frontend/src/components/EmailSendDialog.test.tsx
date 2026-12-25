// The recipient picker opened from a list or from Send Receipt, and as opened after the server refused to choose.
// Invented data only.
import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import EmailSendDialog from './EmailSendDialog';
import InvoiceDetail from './InvoiceDetail';
import Contracts from '../pages/Contracts';
import Quotes from '../pages/Quotes';
import ApiService from '../services/api';
import { NoAnswerError } from '../utils/documentEmail';
import { inTestTime } from '../utils/testTime';

inTestTime();

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u-1', role: 'Admin', is_active: true } }),
}));
jest.mock('../services/api', () => {
  const names = ['getQuotes', 'getQuote', 'getContracts', 'getContract', 'getCompany', 'getEmailLogs', 'markInvoicePaid', 'getInvoice'];
  const calls = Object.fromEntries(names.map((name) => [name, jest.fn()]));
  return {
    __esModule: true,
    default: new Proxy(calls as any, {
      get: (target, key) => (key in target ? target[key] : () => new Promise(() => {})),
    }),
  };
});

const api = ApiService as any;
const person = (id: string, name: string, over: any = {}): any => ({
  id, name, email: `${id}@lotusbay.example.com`, contact_type: 'Billing', is_active: true,
  receives_invoice_emails: true, receives_quote_emails: true, receives_contract_emails: true, ...over,
});
const active = person('kim', 'Kim Accounts');
const inactive = person('gone', 'Gone Person', { is_active: false });
const quote = { id: 'q-1', quote_number: 'Q-TEST-1', company: 'co-1', company_name: 'Lotus Bay Hotel', status: 'Draft',
  currency: 'THB', total_value: 100, valid_from: '2026-12-01', valid_until: '2026-12-31' };
const contract = { id: 'k-1', contract_number: 'TH-TEST-1', company: 'co-1', company_name: 'Lotus Bay Hotel',
  contract_type: 'Annual', status: 'Sent', start_date: '2026-01-01', end_date: '2026-12-31', value: 100, currency: 'THB' };
const invoice: any = { id: 'inv-1', invoice_number: 'INV-TEST-1', receipt_number: 'REC-TEST-1', company: 'co-1',
  company_name: 'Lotus Bay Hotel', status: 'Paid', issue_date: '2026-11-01', due_date: '2026-12-01', amount: 100,
  tax_amount: 0, discount_amount: 0, total_amount: 100, currency: 'THB', line_items: [] };

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  api.getQuotes.mockReset().mockResolvedValue({ results: [quote], count: 1 });
  api.getQuote.mockReset().mockResolvedValue(quote);
  api.getContracts.mockReset().mockResolvedValue({ results: [contract], count: 1 });
  api.getContract.mockReset().mockResolvedValue(contract);
  api.getCompany.mockReset().mockResolvedValue({ contacts: [active, inactive] });
  api.getEmailLogs.mockReset().mockResolvedValue([]);
  api.markInvoicePaid.mockReset();
  api.getInvoice.mockReset().mockResolvedValue(invoice);
});
afterEach(() => jest.restoreAllMocks());

const expectOnlyActive = async () => {
  expect((await screen.findAllByText(/Kim Accounts \(kim@/)).length).toBeGreaterThan(0);
  expect(screen.queryByText(/Gone Person/)).not.toBeInTheDocument();
};
const openRowMenu = async (cell: string, item: string) => {
  const row = (await screen.findByText(cell)).closest('tr')!;
  const buttons = row.querySelectorAll('button');
  fireEvent.click(buttons[buttons.length - 1]);
  fireEvent.click(await screen.findByText(item));
};

test('the quotes list offers active contacts only', async () => {
  render(<MemoryRouter initialEntries={['/quotes']}><Quotes /></MemoryRouter>);
  await openRowMenu('Q-TEST-1', 'Send Quote');
  await expectOnlyActive();
});

test('the contracts list offers active contacts only', async () => {
  render(<MemoryRouter initialEntries={['/contracts']}><Contracts /></MemoryRouter>);
  await openRowMenu('TH-TEST-1', 'Send Email');
  await expectOnlyActive();
});

test('Send Receipt offers active contacts only', async () => {
  render(<InvoiceDetail open invoice={invoice} onClose={jest.fn()} onInvoiceUpdate={jest.fn()} />);
  await waitFor(() => expect(screen.getByRole('button', { name: /Send Receipt/ })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: /Send Receipt/ }));
  await expectOnlyActive();
  expect(screen.getAllByRole('checkbox', { name: /Kim Accounts/ })[0]).toBeChecked();
});

test('Send Receipt starts empty when recording the payment found nobody to send the receipt to', async () => {
  const off = person('kim', 'Kim Accounts', { receives_invoice_emails: false });
  api.getCompany.mockResolvedValue({ contacts: [off, person('pat', 'Pat Front', { contact_type: 'Other' })] });
  api.markInvoicePaid.mockResolvedValue({
    message: 'Invoice marked as paid', receipt_number: 'REC-TEST-1', paid_date: '2026-11-10',
    receipt_email_status: 'failed: x',
    receipt_email_refusal: { code: 'no_recipient', kind: 'receipt', company_id: 'co-1', message: 'Nobody.', error: 'Nobody.' },
  });
  const page = (over: any) => (
    <InvoiceDetail open invoice={{ ...invoice, ...over }} onClose={jest.fn()} onInvoiceUpdate={jest.fn()} />
  );
  api.getInvoice.mockResolvedValueOnce({ ...invoice, status: 'Sent', receipt_number: null });
  const { rerender } = render(page({ status: 'Sent', receipt_number: null }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Mark as Paid' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Mark as Paid' }));
  fireEvent.click(screen.getByRole('button', { name: 'Record without sending' }));
  expect(await screen.findByText(/The receipt was not emailed/)).toBeInTheDocument();
  rerender(page({}));
  await waitFor(() => expect(screen.getByRole('button', { name: /Send Receipt/ })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: /Send Receipt/ }));
  const [kim] = await screen.findAllByRole('checkbox', { name: /Kim Accounts/ });
  expect(kim).toHaveAccessibleName(/Invoice emails off/);
  screen.getAllByRole('checkbox').forEach(box => expect(box).not.toBeChecked());
});

const dialog = (over: any = {}) => (
  <EmailSendDialog open onClose={jest.fn()} documentType="quote" documentId="q-1" documentNumber="Q-TEST-1"
                   companyName="Lotus Bay Hotel" contacts={[active]} onSendSuccess={jest.fn()} onSendEmail={jest.fn()} {...over} />
);

test('the dialog itself leaves out inactive contacts and blank addresses, whatever a page hands it', () => {
  render(dialog({ contacts: [inactive, person('blank', 'No Address', { email: '' }), active] }));
  screen.getAllByRole('checkbox').forEach(box => expect(box).toHaveAccessibleName(/Kim Accounts/));
  expect(screen.queryByText(/Gone Person|No Address/)).not.toBeInTheDocument();
});

test('with only inactive contacts the dialog says so and cannot send', () => {
  render(dialog({ contacts: [inactive] }));
  expect(screen.getByText(/no active contact with an email address/i)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Send Email/ })).toBeDisabled();
});

test('a company with nobody to offer never keeps the people ticked for the one before', () => {
  const { rerender } = render(dialog());
  expect(screen.getByRole('button', { name: /Send Email/ })).toBeEnabled();
  rerender(dialog({ documentId: 'q-2', documentNumber: 'Q-TEST-2', companyName: 'Second Hotel', contacts: [] }));
  expect(screen.getByRole('button', { name: /Send Email/ })).toBeDisabled();
});

test('after a refusal the picker starts empty, whatever the settings say', () => {
  render(dialog({ chooseRecipients: true }));
  screen.getAllByRole('checkbox').forEach(box => expect(box).not.toBeChecked());
});

const nobodyTicked = async (setting: string) => {
  const [kim] = await screen.findAllByRole('checkbox', { name: /Kim Accounts/ });
  expect(kim).toHaveAccessibleName(new RegExp(setting));
  screen.getAllByRole('checkbox').forEach(box => expect(box).not.toBeChecked());
  expect(screen.getByText(/Nobody was ticked/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Send Email/ })).toBeDisabled();
};
const allOff = person('kim', 'Kim Accounts', {
  contact_type: 'Primary', receives_quote_emails: false, receives_contract_emails: false, receives_invoice_emails: false });

test('the quotes list ticks nobody whose quote emails are off', async () => {
  api.getCompany.mockResolvedValue({ contacts: [allOff] });
  render(<MemoryRouter initialEntries={['/quotes']}><Quotes /></MemoryRouter>);
  await openRowMenu('Q-TEST-1', 'Send Quote');
  await nobodyTicked('Quote emails off');
});

test('the contracts list ticks nobody whose contract emails are off', async () => {
  api.getCompany.mockResolvedValue({ contacts: [allOff] });
  render(<MemoryRouter initialEntries={['/contracts']}><Contracts /></MemoryRouter>);
  await openRowMenu('TH-TEST-1', 'Send Email');
  await nobodyTicked('Contract emails off');
});

test('Send Receipt ticks nobody whose invoice emails are off', async () => {
  api.getCompany.mockResolvedValue({ contacts: [allOff] });
  render(<InvoiceDetail open invoice={invoice} onClose={jest.fn()} onInvoiceUpdate={jest.fn()} />);
  await waitFor(() => expect(screen.getByRole('button', { name: /Send Receipt/ })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: /Send Receipt/ }));
  await nobodyTicked('Invoice emails off');
});

test('the note that nobody was ticked in advance stays in place when somebody is ticked', () => {
  render(dialog({ contacts: [allOff] }));
  const note = () => screen.getByText(/Nobody was ticked/);
  const [kim] = screen.getAllByRole('checkbox', { name: /Kim Accounts/ });
  expect(note()).toBeVisible();
  fireEvent.click(kim);
  // It stays, so the list does not move under a second click, and it is true before and after.
  expect(note()).toBeVisible();
  expect(note()).toHaveTextContent('in advance');
});

test('the note does not blame the settings when the user unticked everybody', () => {
  render(dialog());
  fireEvent.click(screen.getAllByRole('checkbox', { name: /Kim Accounts/ })[0]);
  expect(screen.queryByText(/switched off/)).toBeNull();
  expect(screen.getByRole('button', { name: /Send Email/ })).toBeDisabled();
});

// Two rows, one after the other; the first row's answer comes last.
const lateRow = async (cells: string[], item: string, first: jest.Mock, one: any, two: any) => {
  let answerFirst: (value: any) => void = () => {};
  first.mockReset().mockImplementation((id: string) => (id === one.id ? new Promise((resolve) => { answerFirst = resolve; }) : Promise.resolve(two)));
  api.getCompany.mockReset().mockImplementation(async (id: string) => ({ contacts: [id === 'co-1' ? active : person('sam', 'Sam Second')] }));
  await openRowMenu(cells[0], item);
  fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
  await openRowMenu(cells[1], item);
  expect((await screen.findAllByRole('checkbox', { name: /Sam Second/ }))[0]).toBeChecked();
  await act(async () => { answerFirst(one); });
  await act(async () => {});
  expect(screen.getAllByRole('checkbox', { name: /Sam Second/ })[0]).toBeChecked();
  expect(screen.queryByText(/Kim Accounts/)).toBeNull();
};

test('the quotes list keeps the window of the quote chosen last', async () => {
  const two = { ...quote, id: 'q-2', quote_number: 'Q-TEST-2', company: 'co-2', company_name: 'Second Hotel' };
  api.getQuotes.mockResolvedValue({ results: [quote, two], count: 2 });
  render(<MemoryRouter initialEntries={['/quotes']}><Quotes /></MemoryRouter>);
  await lateRow(['Q-TEST-1', 'Q-TEST-2'], 'Send Quote', api.getQuote, quote, two);
});

test('the contracts list keeps the window of the contract chosen last', async () => {
  const two = { ...contract, id: 'k-2', contract_number: 'TH-TEST-2', company: 'co-2', company_name: 'Second Hotel' };
  api.getContracts.mockResolvedValue({ results: [contract, two], count: 2 });
  render(<MemoryRouter initialEntries={['/contracts']}><Contracts /></MemoryRouter>);
  await lateRow(['TH-TEST-1', 'TH-TEST-2'], 'Send Email', api.getContract, contract, two);
});

// A menu that was closed before the answer came: nothing opens later, on its own or over something else.
const dismissedSend = async (cells: string[], item: string, first: jest.Mock, one: any) => {
  let answer: (value: any) => void = () => {};
  first.mockReset().mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
  const nothingOpens = async () => {
    await act(async () => { answer(one); });
    await act(async () => {});
    expect(screen.queryByRole('button', { name: /Send Email/ })).toBeNull();
  };
  await openRowMenu(cells[0], item);
  fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
  await nothingOpens();
  // Again, and now the menu of another row is open when the answer comes.
  await openRowMenu(cells[0], item);
  fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
  const buttons = (await screen.findByText(cells[1])).closest('tr')!.querySelectorAll('button');
  fireEvent.click(buttons[buttons.length - 1]);
  await nothingOpens();
  expect(screen.getByRole('menu')).toBeInTheDocument();
};

test('the quotes list drops a send whose menu was closed', async () => {
  api.getQuotes.mockResolvedValue({ results: [quote, { ...quote, id: 'q-2', quote_number: 'Q-TEST-2' }], count: 2 });
  render(<MemoryRouter initialEntries={['/quotes']}><Quotes /></MemoryRouter>);
  await dismissedSend(['Q-TEST-1', 'Q-TEST-2'], 'Send Quote', api.getQuote, quote);
});

test('the contracts list drops a send whose menu was closed', async () => {
  api.getContracts.mockResolvedValue({ results: [contract, { ...contract, id: 'k-2', contract_number: 'TH-TEST-2' }], count: 2 });
  render(<MemoryRouter initialEntries={['/contracts']}><Contracts /></MemoryRouter>);
  await dismissedSend(['TH-TEST-1', 'TH-TEST-2'], 'Send Email', api.getContract, contract);
});

test('when no answer came, the window says the email may have gone out and offers no second send', async () => {
  const onSendEmail = jest.fn().mockRejectedValue(new NoAnswerError());
  const onSendSuccess = jest.fn();
  const onClose = jest.fn();
  render(dialog({ onSendEmail, onSendSuccess, onClose }));
  fireEvent.click(screen.getByRole('button', { name: /Send Email/ }));
  const window = await screen.findByRole('dialog', { name: 'The email may have gone out' });
  expect(window).toHaveTextContent(/No answer came from the server.*kim@lotusbay\.example\.com.*email history of this quote/);
  expect(screen.queryByRole('button', { name: /Send/ })).toBeNull();
  // Closing it makes the page load the document and its email history again.
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(onSendSuccess).toHaveBeenCalledWith(expect.stringMatching(/may or may not have been sent/), true);
  expect(onClose).toHaveBeenCalled();
  expect(onSendEmail).toHaveBeenCalledTimes(1);
});
