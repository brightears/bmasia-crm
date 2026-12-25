import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AIEmailDrafts from './AIEmailDrafts';
import ApiService from '../services/api';

jest.mock('../components/RichTextEditor', () => ({ __esModule: true, default: ({ value, onChange }: any) => <textarea aria-label="Email" value={value} onChange={(e) => onChange(e.target.value)} /> }));
jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getAIEmailDrafts', 'approveAIEmailDraft', 'editAndApproveAIEmailDraft', 'rejectAIEmailDraft'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const draft = {
  id: 'd-1', subject: 'Music for your lobby', body_html: '<p>Hello</p><script>window.ran = true</script>', edited_subject: '', edited_body_html: '', status: 'pending_review', is_expired: false,
  expires_at: '2099-01-01T03:00:00Z', contact_name: 'Anna Test', contact_email: 'anna@example.com', company_name: 'Test Resort', sequence_name: 'Follow-up', step_number: 1,
};
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset().mockResolvedValue({}));
  api.getAIEmailDrafts.mockResolvedValue({ count: 1, results: [draft] });
});
const open = async () => {
  render(<MemoryRouter><AIEmailDrafts /></MemoryRouter>);
  fireEvent.click(await screen.findByText('Anna Test'));
  return screen.findByRole('dialog', { name: 'Review email' });
};

test('sending asks first, a refusal says why, and nothing in the email can run', async () => {
  api.approveAIEmailDraft.mockRejectedValue({ response: { status: 400, data: { error: 'This draft has expired.' } } });
  const review = await open();
  expect(within(review).getByTitle('Email')).toHaveAttribute('sandbox', '');
  fireEvent.click(within(review).getByRole('button', { name: 'Approve and Send' }));
  expect(api.approveAIEmailDraft).not.toHaveBeenCalled();
  const confirm = await screen.findByRole('dialog', { name: 'Send this email to anna@example.com?' });
  fireEvent.click(within(confirm).getByRole('button', { name: 'Approve and Send' }));
  expect(await within(confirm).findByText('This draft has expired.')).toBeInTheDocument();
});

test('a changed text is the one that is sent', async () => {
  const review = await open();
  fireEvent.click(within(review).getByRole('button', { name: 'Edit' }));
  fireEvent.change(screen.getByLabelText('Email', { selector: 'textarea' }), { target: { value: '<p>Hello Anna</p>' } });
  fireEvent.click(screen.getByRole('button', { name: 'Approve and Send' }));
  const confirm = await screen.findByRole('dialog', { name: /Send this email/ });
  fireEvent.click(within(confirm).getByRole('button', { name: 'Approve and Send' }));
  await waitFor(() => expect(api.editAndApproveAIEmailDraft).toHaveBeenCalledWith('d-1', { subject: 'Music for your lobby', body_html: '<p>Hello Anna</p>' }));
  expect(api.approveAIEmailDraft).not.toHaveBeenCalled();
});
