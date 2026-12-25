// An email request without an answer: the email may have gone out, so no screen offers a plain second try. Invented data.
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ConfirmDialog from './ui/ConfirmDialog';
import MarkPaidDialog from './MarkPaidDialog';
import InterruptedSteps from './InterruptedSteps';
import ApiService from '../services/api';
import { NoAnswerError } from '../utils/documentEmail';
import { inTestTime } from '../utils/testTime';

inTestTime();

jest.mock('../services/api', () => ({ __esModule: true, default: {
  markInvoicePaid: jest.fn(), getInterruptedSequenceSteps: jest.fn(), getOverdueSequenceSteps: jest.fn(), sendSequenceStepNow: jest.fn(),
} }));
const api = ApiService as any;
beforeEach(() => { sessionStorage.clear(); jest.spyOn(console, 'error').mockImplementation(() => {}); });
afterEach(() => jest.restoreAllMocks());

test('a confirmed send without an answer leaves only Close; another failure can be tried again', async () => {
  const onConfirm = jest.fn().mockRejectedValueOnce(new Error('x')).mockRejectedValue(new NoAnswerError());
  render(<ConfirmDialog open title="Send?" confirmLabel="Send Now" onConfirm={onConfirm} onClose={jest.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Send Now' }));
  expect(await screen.findByText(/Please try again/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Send Now' }));
  expect(await screen.findByText(/may have gone out/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Send Now' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled();
});

test('a payment without an answer says that it may be recorded, and the page loads the invoice again', async () => {
  api.markInvoicePaid.mockRejectedValue(new NoAnswerError());
  const onConflict = jest.fn();
  const invoice: any = { id: 'i-1', invoice_number: 'INV-TEST-1', status: 'Sent', total_amount: 100, currency: 'THB', company_name: 'Test Resort' };
  render(<MarkPaidDialog open invoice={invoice} onClose={jest.fn()} onRecorded={jest.fn()} onConflict={onConflict} />);
  fireEvent.click(screen.getByRole('button', { name: 'Record and email receipt' }));
  expect(await screen.findByText(/payment may be recorded and the receipt sent/)).toBeInTheDocument();
  expect(onConflict).toHaveBeenCalled();
});

test('an overdue step sent without an answer says that the email may have gone out', async () => {
  api.getInterruptedSequenceSteps.mockResolvedValue([]);
  const step = { id: 'x-1', enrollment: 'e-1', step_name: 'Hello', sequence_name: 'Welcome', contact_name: 'Kim Test', scheduled_for: '2026-11-01T00:00:00Z' };
  api.getOverdueSequenceSteps.mockResolvedValue([step, { ...step, id: 'x-2', step_name: 'Second' }]);
  api.sendSequenceStepNow.mockRejectedValue(new NoAnswerError());
  render(<MemoryRouter><InterruptedSteps /></MemoryRouter>);
  fireEvent.click((await screen.findAllByRole('button', { name: 'Send now' }))[0]);
  fireEvent.click(screen.getByRole('button', { name: 'Yes, email Kim Test now' }));
  await waitFor(() => expect(api.sendSequenceStepNow).toHaveBeenCalledWith('e-1'));
  expect(await screen.findByText(/may have gone out/)).toBeInTheDocument();

  // The same step again: only after the tick. The other step of this contact was never sent: no reminder there.
  await waitFor(() => expect(screen.getAllByRole('button', { name: 'Send now' })[0]).toBeEnabled());
  fireEvent.click(screen.getAllByRole('button', { name: 'Send now' })[0]);
  expect(screen.getByRole('button', { name: 'Send anyway' })).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox', { name: /checked the email history/ }));
  expect(screen.getByRole('button', { name: 'Send anyway' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  fireEvent.click(screen.getAllByRole('button', { name: 'Send now' })[1]);
  expect(screen.getByRole('button', { name: 'Yes, email Kim Test now' })).toBeEnabled();
});
