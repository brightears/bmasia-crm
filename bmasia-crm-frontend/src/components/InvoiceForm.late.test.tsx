// The form closed while an invoice was still being saved and sent, and opened for the next one. Invented data only.
import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import InvoiceForm from './InvoiceForm';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const calls: Record<string, any> = { updateInvoice: jest.fn(), sendInvoice: jest.fn() };
  return {
    __esModule: true,
    default: new Proxy(calls, { get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})) }),
  };
});

const api = ApiService as any;
const company: any = { id: 'co-1', name: 'Test Resort', billing_entity: 'BMAsia Limited', country: 'Hong Kong' };
const invoice = (n: number): any => ({
  id: `inv-${n}`, invoice_number: `INV-TEST-${n}`, company: 'co-1', company_name: 'Test Resort', contract: null, status: 'Draft',
  issue_date: '2026-11-01', due_date: '2026-12-01', amount: 100, tax_amount: 0, discount_amount: 0, total_amount: 100, currency: 'USD',
  billing_entity: '', payment_terms: 'Net 30',
  line_items: [{ description: 'Music service', product_service: 'Music service', quantity: 1, unit_price: 100, tax_rate: 0, total: 100 }],
});
const refusal = { response: { status: 422, data: { code: 'no_recipient', kind: 'invoice', company_id: 'co-1', message: 'No contact is set to receive invoice emails.' } } };
const onClose = jest.fn();
const onSave = jest.fn();
const onLateProblem = jest.fn();
const form = (n: number, open = true) => (
  <InvoiceForm open={open} mode="edit" invoice={invoice(n)} companies={[company]} onClose={onClose} onSave={onSave} onLateProblem={onLateProblem} />
);
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  [onClose, onSave, onLateProblem, api.updateInvoice, api.sendInvoice].forEach((mock) => mock.mockReset());
  api.updateInvoice.mockImplementation(async (id: string) => invoice(Number(id.slice(4))));
});
afterEach(() => jest.restoreAllMocks());

const saveAndSend = async () => {
  fireEvent.click(await screen.findByLabelText('Send invoice via email after saving'));
  fireEvent.click(screen.getByRole('button', { name: 'Update Invoice' }));
};

test('a refused email names its invoice', async () => {
  api.sendInvoice.mockRejectedValue(refusal);
  render(form(1));
  await saveAndSend();
  expect(await screen.findByText(/^Invoice INV-TEST-1 is saved but was not sent\. No contact/)).toBeInTheDocument();
  expect(onLateProblem).not.toHaveBeenCalled();
});

test('a refusal for the invoice before is told to the page, not shown in the form of the next one', async () => {
  let refuse: (error: any) => void = () => {};
  api.sendInvoice.mockImplementation(() => new Promise((resolve, reject) => { refuse = reject; }));
  const { rerender } = render(form(1));
  await saveAndSend();
  await waitFor(() => expect(api.sendInvoice).toHaveBeenCalledWith('inv-1'));
  rerender(form(1, false));
  rerender(form(2));
  expect(screen.getByRole('button', { name: 'Update Invoice' })).toBeEnabled();
  await act(async () => { refuse(refusal); });
  expect(screen.queryByText('Not sent')).toBeNull();
  expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ id: 'inv-1' }));
  expect(onLateProblem).toHaveBeenCalledWith(expect.stringMatching(/^Invoice INV-TEST-1 is saved but was not sent\. No contact/));
  expect(onClose).not.toHaveBeenCalled();
});

test('a save that finishes late neither closes the form of the next invoice nor puts its error there', async () => {
  const saves: Array<{ resolve: (value: any) => void; reject: (error: any) => void }> = [];
  api.updateInvoice.mockImplementation(() => new Promise((resolve, reject) => { saves.push({ resolve, reject }); }));
  const { rerender } = render(form(1));
  fireEvent.click(await screen.findByRole('button', { name: 'Update Invoice' }));
  rerender(form(1, false));
  rerender(form(2));
  await act(async () => { saves[0].resolve(invoice(1)); });
  expect(onSave).toHaveBeenCalledTimes(1);
  expect(onClose).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Update Invoice' }));
  rerender(form(2, false));
  rerender(form(3));
  await act(async () => { saves[1].reject({ response: { status: 400, data: { due_date: ['Wrong date.'] } } }); });
  expect(screen.queryByText(/Wrong date/)).toBeNull();
  expect(onLateProblem).toHaveBeenCalledWith(expect.stringMatching(/^Invoice INV-TEST-2 was not saved\. .*Wrong date/));
});
