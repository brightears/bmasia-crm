// Approving a draft for a contact who left or opted out: the page shows the server's reason. Invented data only.
import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AIEmailDrafts from './AIEmailDrafts';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const calls: any = { getAIEmailDrafts: jest.fn(), approveAIEmailDraft: jest.fn() };
  return {
    __esModule: true,
    default: new Proxy(calls, { get: (target, key) => (key in target ? target[key] : () => new Promise(() => {})) }),
  };
});

const api = ApiService as any;
const draft = {
  id: 'd-1', status: 'pending_review', subject: 'Hello', body_html: '<p>Hi</p>', contact_name: 'Kim Enrolled', contact_email: 'kim@example.com',
  sequence_name: 'Follow-up', step_number: 1,
  company_name: 'Lotus Bay Hotel', created_at: '2026-12-24T10:00:00Z',
  expires_at: '2099-12-25T10:00:00Z',
};

beforeEach(() => {
  api.getAIEmailDrafts.mockReset().mockResolvedValue({ results: [draft], count: 1 });
  api.approveAIEmailDraft.mockReset();
});

const approve = async () => {
  render(<MemoryRouter><AIEmailDrafts /></MemoryRouter>);
  fireEvent.click(await screen.findByText('Kim Enrolled'));
  fireEvent.click(await screen.findByRole('button', { name: 'Approve and Send' }));
  const confirm = await screen.findByRole('dialog', { name: /Send this email to/ });
  fireEvent.click(within(confirm).getByRole('button', { name: 'Approve and Send' }));
};

test('a draft whose contact left shows the reason', async () => {
  api.approveAIEmailDraft.mockRejectedValue({
    response: { status: 409, data: { code: 'contact_unavailable', error: 'Not sent: contact inactive' } },
  });
  await approve();
  expect(await screen.findByText('Not sent: contact inactive')).toBeInTheDocument();
});

// The server answers 500 also when the email may have left. "Try again" would then invite a second email.
test('a send the mail server did not confirm says that it may have been sent', async () => {
  const error = 'Sending was started and the mail server did not confirm this email, so it may have been sent.';
  api.approveAIEmailDraft.mockRejectedValue({ response: { status: 500, data: { error } } });
  await approve();
  expect(await screen.findByText(error)).toBeInTheDocument();
  expect(screen.queryByText(/try again/i)).not.toBeInTheDocument();
});

test('a failure without a reason keeps the fixed message', async () => {
  api.approveAIEmailDraft.mockRejectedValue(new Error('Network Error'));
  await approve();
  expect(await screen.findByText('That did not work. Please try again.')).toBeInTheDocument();
});
