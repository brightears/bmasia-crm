import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import EmailAutomations from './EmailAutomations';
import SequenceDetail from './SequenceDetail';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getEmailSequences', 'getEmailSequence', 'updateEmailSequence', 'getSequenceSteps', 'createSequenceStep', 'updateSequenceStep', 'getSequenceEnrollments',
    'createSequenceEnrollment', 'resumeSequenceEnrollment', 'deleteSequenceEnrollment', 'getSequenceStepExecutions', 'getEmailTemplates', 'getContacts'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const sequence = { id: 's-1', name: 'Welcome emails', description: '', status: 'paused', sequence_type: 'manual', total_steps: 1, active_enrollments: 0, created_at: '2026-03-04T03:00:00Z', created_by_name: 'Alex Test' };
const step = { id: 'st-1', sequence: 's-1', step_number: 1, name: 'Hello', email_template: 't-old', email_template_name: 'Old hello', delay_days: 0, is_active: true };
const enrollment = { id: 'e-1', contact_email: 'anna@example.com', company_name: 'Test Resort', status: 'paused', progress: '1/2 (50.0%)', enrolled_at: '2026-03-04T03:00:00Z' };
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset().mockResolvedValue({ results: [], count: 0 }));
  api.getEmailSequence.mockResolvedValue(sequence);
  api.getSequenceSteps.mockResolvedValue({ results: [step], count: 1 });
  api.getSequenceEnrollments.mockResolvedValue({ results: [enrollment], count: 60 });
});
const show = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/email-automations" element={<EmailAutomations />} />
      <Route path="/email-automations/:id" element={<SequenceDetail />} />
    </Routes>
  </MemoryRouter>
);

test('the type filter works, and seasonal automations are not called manual', async () => {
  api.getEmailSequences.mockResolvedValue({ count: 2, results: [sequence, { ...sequence, id: 's-2', name: 'Songkran greeting', sequence_type: 'auto_seasonal_songkran' }] });
  show('/email-automations?type=auto');
  expect(await screen.findByText('Songkran greeting')).toBeInTheDocument();
  expect(screen.getByText('Automatic: Songkran')).toBeInTheDocument();
  expect(screen.queryByText('Welcome emails')).not.toBeInTheDocument();
});

test('all contacts are counted and can be reached page by page', async () => {
  show('/email-automations/s-1');
  expect(await screen.findByText('Contacts (60)')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /next page/i }));
  await waitFor(() => expect(api.getSequenceEnrollments).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2, page_size: 25 })));
});

test('resuming asks first, and a refusal says why', async () => {
  api.resumeSequenceEnrollment.mockRejectedValue({ response: { status: 400, data: { status: ['Contact has unsubscribed.'] } } });
  show('/email-automations/s-1');
  fireEvent.click(await screen.findByRole('button', { name: 'Resume anna@example.com' }));
  expect(api.resumeSequenceEnrollment).not.toHaveBeenCalled();
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Resume' }));
  expect(await screen.findByText(/Contact has unsubscribed/)).toBeInTheDocument();
});

test('resuming shows what a person still has to do', async () => {
  api.resumeSequenceEnrollment.mockResolvedValue({ resume_note: 'Step 2 was planned more than a week ago, so it is not sent on its own.' });
  show('/email-automations/s-1');
  fireEvent.click(await screen.findByRole('button', { name: 'Resume anna@example.com' }));
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Resume' }));
  expect(await screen.findByText(/Contact resumed\. Step 2 was planned more than a week ago/)).toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, 50)); // the snackbar listens for clicks a moment after it opens
  fireEvent.click(document.body);
  await new Promise((resolve) => setTimeout(resolve, 400));
  expect(screen.getByText(/Contact resumed\. Step 2/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Close message' }));
  await waitFor(() => expect(screen.queryByText(/Contact resumed/)).toBeNull());
});

test('an email whose template was switched off keeps it, and typing survives the templates loading', async () => {
  let arrive: (value: any) => void = () => {};
  api.getEmailTemplates.mockReturnValue(new Promise((resolve) => { arrive = resolve; }));
  show('/email-automations/s-1');
  fireEvent.click(await screen.findByRole('button', { name: 'Edit Hello' }));
  const dialog = await screen.findByRole('dialog', { name: 'Edit email' });
  fireEvent.change(within(dialog).getByLabelText(/^Name/), { target: { value: 'Hello again' } });
  arrive({ count: 2, results: [{ id: 't-old', name: 'Old hello', subject: 'Hi', is_active: false }, { id: 't-new', name: 'New hello', subject: 'Hey', is_active: true }] });
  expect(await within(dialog).findByText('Old hello (inactive)')).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateSequenceStep).toHaveBeenCalledWith('st-1', expect.objectContaining({ name: 'Hello again', email_template: 't-old', step_number: 1 })));
});

test('a contact who is already in it is explained in plain words', async () => {
  api.getContacts.mockResolvedValue({ count: 1, results: [{ id: 'c-1', name: 'Anna Test', company_name: 'Test Resort', email: 'anna@example.com' }] });
  api.createSequenceEnrollment.mockRejectedValue({ response: { status: 400, data: { non_field_errors: ['The fields sequence, contact must make a unique set.'] } } });
  show('/email-automations/s-1');
  fireEvent.click(await screen.findByRole('button', { name: 'Add Contact' }));
  const dialog = await screen.findByRole('dialog', { name: 'Add contact' });
  fireEvent.change(within(dialog).getByLabelText(/Contact/), { target: { value: 'Anna' } });
  fireEvent.click(await screen.findByRole('option', { name: /Anna Test/ }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Add Contact' }));
  expect(await within(dialog).findByText('This contact is already in this automation.')).toBeInTheDocument();
});
