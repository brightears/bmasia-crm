import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import SendDocumentDialog from './SendDocumentDialog';
import ApiService from '../services/api';
import { describeSend } from '../utils/documentEmail';
import { inTestTime } from '../utils/testTime';

inTestTime();

jest.mock('../services/api', () => ({ __esModule: true, default: { getCompany: jest.fn(), sendQuoteEmail: jest.fn(), sendInvoiceEmail: jest.fn() } }));

// Invented data.
const api = ApiService as any;
const quote: any = { id: 'q-1', company: 'co-1', company_name: 'Test Resort', quote_number: 'Q-1', currency: 'THB', total_value: 1000 };
const contact = (id: string, more: object) => ({ id, name: id, email: `${id}@example.com`, contact_type: 'Primary', is_active: true, receives_quote_emails: true, ...more });
beforeEach(() => {
  api.getCompany.mockReset().mockResolvedValue({ contacts: [contact('stays', {}), contact('second', {}), contact('left', { is_active: false }), contact('noaddress', { email: '' })] });
  api.sendQuoteEmail.mockReset();
});
const open = async () => {
  const onSent = jest.fn();
  const onClose = jest.fn();
  render(<SendDocumentDialog type="quote" document={quote} onClose={onClose} onSent={onSent} />);
  await screen.findByText(/stays@example.com/);
  return { onSent, onClose };
};

test('a contact who left, or has no address, is neither listed nor written to', async () => {
  api.sendQuoteEmail.mockResolvedValue({ message: 'Quote sent successfully to 2 recipient(s)' });
  const { onSent } = await open();
  expect(screen.queryByText(/^left/)).toBeNull();
  expect(screen.queryByText(/noaddress/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Send Email' }));
  await waitFor(() => expect(onSent).toHaveBeenCalledWith('Quote sent to stays@example.com, second@example.com'));
  expect(api.sendQuoteEmail.mock.calls[0][1].recipients).toEqual(['stays@example.com', 'second@example.com']);
});

test('when only some addresses worked, the window says which one did not', async () => {
  api.sendQuoteEmail.mockResolvedValue({
    message: 'Quote sent successfully to 1 recipient(s)',
    email_details: [{ to_email: 'second@example.com', status: 'failed' }, { to_email: 'stays@example.com', status: 'sent' }, { to_email: 'second@example.com', status: 'sent' }],
  });
  const { onSent, onClose } = await open();
  fireEvent.click(screen.getByRole('button', { name: 'Send Email' }));
  const text = 'Quote sent to stays@example.com, but not delivered to second@example.com.';
  expect(await screen.findByText(text)).toBeInTheDocument();
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(onSent).toHaveBeenCalledWith(text, true);
  expect(api.sendQuoteEmail).toHaveBeenCalledTimes(1);
});

test('an answer that gives only the number of addresses is compared with the number asked for', () => {
  expect(describeSend('Contract', ['a@example.com', 'b@example.com'], { message: 'Contract sent successfully to 1 recipient(s)' })).toMatchObject({ partial: true, text: expect.stringContaining('only 1 of 2') });
  expect(describeSend('Contract', ['a@example.com'], undefined)).toEqual({ partial: false, text: 'Contract sent to a@example.com' });
});

test('an invoice ticks the billing contact only, and nobody when the billing contact has no address', async () => {
  const invoice: any = { id: 'i-1', company: 'co-1', company_name: 'Test Resort', invoice_number: 'INV-1', currency: 'THB', total_amount: 1000 };
  const people = [contact('front', { receives_invoice_emails: true }), contact('billing', { contact_type: 'Billing', receives_invoice_emails: true })];
  api.getCompany.mockResolvedValue({ contacts: people });
  const show = () => render(<SendDocumentDialog type="invoice" document={invoice} onClose={jest.fn()} onSent={jest.fn()} />);
  const { unmount } = show();
  expect((await screen.findAllByRole('checkbox', { name: /^billing/ }))[0]).toBeChecked();
  expect(screen.getAllByRole('checkbox', { name: /^front/ })[0]).not.toBeChecked();
  unmount();
  api.getCompany.mockResolvedValue({ contacts: [people[0], { ...people[1], email: '' }] });
  show();
  expect((await screen.findAllByRole('checkbox', { name: /^front/ }))[0]).not.toBeChecked();
});

test('another document under the same window: only its own company is offered, whatever arrives late', async () => {
  const answers: Record<string, (value: any) => void> = {};
  api.getCompany.mockReset().mockImplementation((company: string) => new Promise((resolve) => { answers[company] = resolve; }));
  const window = (document: any) => <SendDocumentDialog type="quote" document={document} onClose={jest.fn()} onSent={jest.fn()} />;
  const other = { ...quote, id: 'q-2', company: 'co-2', company_name: 'Second Hotel', quote_number: 'Q-2' };
  const { rerender } = render(window(quote));
  expect(screen.getByText(/Loading the contacts of Test Resort/)).toBeInTheDocument();
  await act(async () => answers['co-1']({ contacts: [contact('first', {})] }));
  expect(screen.getAllByText(/first@example.com/).length).toBeGreaterThan(0);

  rerender(window(other));
  expect(screen.queryByText(/first@example.com/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Send Email' })).toBeNull();
  await act(async () => answers['co-2']({ contacts: [contact('second', {})] }));
  expect(screen.getAllByRole('checkbox', { name: /second@example.com/ })[0]).toBeChecked();
  expect(screen.queryByText(/first@example.com/)).toBeNull();
});
