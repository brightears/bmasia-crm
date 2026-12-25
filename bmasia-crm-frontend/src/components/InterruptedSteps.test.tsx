// Emails interrupted while sending are shown to an Admin, who settles each one. Invented data only.
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import InterruptedSteps from './InterruptedSteps';
import ApiService from '../services/api';

jest.mock('../services/api', () => ({
  __esModule: true,
  default: {
    getInterruptedSequenceSteps: jest.fn(), releaseSequenceStep: jest.fn(), getOverdueSequenceSteps: jest.fn(),
    sendSequenceStepNow: jest.fn(), pauseSequenceEnrollment: jest.fn(),
  },
}));

const api = ApiService as any;
const step = (status?: string) => ({
  id: 'x-1', sequence_name: 'Welcome', step_name: 'Step 1', contact_name: 'Kim Example',
  interrupted_at: '2026-12-25T01:00:00Z', note: '',
  email_logs: status ? [{ id: 'l-1', status, subject: 'Hello', created_at: '2026-12-25T01:00:01Z', sent_at: null }] : [],
});

beforeEach(() => {
  jest.clearAllMocks();
  jest.spyOn(console, 'error').mockImplementation(() => {});
  api.releaseSequenceStep.mockResolvedValue(undefined);
  api.getInterruptedSequenceSteps.mockResolvedValue([]);
  api.getOverdueSequenceSteps.mockResolvedValue([]);
});
afterEach(() => jest.restoreAllMocks());

test('shows nothing when no email was interrupted', async () => {
  api.getInterruptedSequenceSteps.mockResolvedValue([]);
  const { container } = render(<InterruptedSteps />);
  await waitFor(() => expect(api.getInterruptedSequenceSteps).toHaveBeenCalled());
  expect(container).toBeEmptyDOMElement();
});

test.each([[/It was sent/, true], [/It was not sent/, false]])('releases with the answer given: %s', async (name, left) => {
  api.getInterruptedSequenceSteps.mockResolvedValueOnce([step('pending')]).mockResolvedValue([]);
  render(<InterruptedSteps />);
  expect(await screen.findByText(/Kim Example was interrupted while sending/)).toHaveTextContent(/cannot tell/);
  fireEvent.click(screen.getByRole('button', { name }));
  await waitFor(() => expect(screen.queryByText(/was interrupted/)).not.toBeInTheDocument());
  expect(api.releaseSequenceStep).toHaveBeenCalledTimes(1);
  expect(api.releaseSequenceStep).toHaveBeenCalledWith('x-1', left);
});

test('an email the log knows as sent cannot be sent again', async () => {
  api.getInterruptedSequenceSteps.mockResolvedValue([step('sent')]);
  render(<InterruptedSteps />);
  expect(await screen.findByRole('button', { name: /It was not sent/ })).toBeDisabled();
});

test('a refused release says why and keeps the step', async () => {
  api.getInterruptedSequenceSteps.mockResolvedValue([step()]);
  api.releaseSequenceStep.mockRejectedValue({ response: { data: { error: 'It was settled already.' } } });
  render(<InterruptedSteps />);
  fireEvent.click(await screen.findByRole('button', { name: /It was not sent/ }));
  expect(await screen.findByText('It was settled already.')).toBeInTheDocument();
  expect(screen.getByText(/was interrupted/)).toBeInTheDocument();
});

test('says that an email may have been sent, whatever its log says', async () => {
  api.getInterruptedSequenceSteps.mockResolvedValue([{ ...step('failed'), note: 'It may have been sent.' }]);
  render(<InterruptedSteps />);
  expect(await screen.findByText(/It may have been sent/)).not.toHaveTextContent(/did not leave/);
});

const late = {
  id: 'x-2', enrollment: 'e-2', sequence_name: 'Welcome', step_name: 'Step 2', contact_name: 'Lee Example',
  scheduled_for: '2026-09-25T01:00:00Z',
};

test('an overdue email is sent only after a second yes', async () => {
  api.getOverdueSequenceSteps.mockResolvedValueOnce([late]).mockResolvedValue([]);
  render(<InterruptedSteps />);
  fireEvent.click(await screen.findByRole('button', { name: 'Send now' }));
  expect(api.sendSequenceStepNow).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Yes, email Lee Example now' }));
  await waitFor(() => expect(screen.queryByText(/Lee Example/)).not.toBeInTheDocument());
  expect(api.sendSequenceStepNow).toHaveBeenCalledTimes(1);
  expect(api.sendSequenceStepNow).toHaveBeenCalledWith('e-2');
});

test('an overdue email can be paused, and a refusal is shown', async () => {
  api.getOverdueSequenceSteps.mockResolvedValue([late]);
  api.pauseSequenceEnrollment.mockRejectedValue({ response: { data: { error: 'Not now.' } } });
  render(<InterruptedSteps />);
  fireEvent.click(await screen.findByRole('button', { name: 'Pause' }));
  expect(await screen.findByText('Not now.')).toBeInTheDocument();
  expect(api.pauseSequenceEnrollment).toHaveBeenCalledWith('e-2');
});
