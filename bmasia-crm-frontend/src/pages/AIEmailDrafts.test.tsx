// Approving a draft for a contact who left or opted out: the page shows the server's reason. Invented data only.
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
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
  id: 'd-1', status: 'pending_review', subject: 'Hello', body_html: '<p>Hi</p>', contact_name: 'Kim Enrolled',
  company_name: 'Lotus Bay Hotel', opportunity_name: 'Deal', created_at: '2026-12-24T10:00:00Z',
  expires_at: '2099-12-25T10:00:00Z',
};

beforeEach(() => {
  api.getAIEmailDrafts.mockReset().mockResolvedValue({ results: [draft], count: 1 });
  api.approveAIEmailDraft.mockReset();
});

const approve = async () => {
  render(<MemoryRouter><AIEmailDrafts /></MemoryRouter>);
  fireEvent.click((await screen.findAllByRole('button', { name: /^Approve/ }))[0]);
};

test('a draft whose contact left shows the reason', async () => {
  api.approveAIEmailDraft.mockRejectedValue({
    response: { status: 409, data: { code: 'contact_unavailable', error: 'Not sent: contact inactive' } },
  });
  await approve();
  expect(await screen.findByText('Not sent: contact inactive')).toBeInTheDocument();
});

test('any other failure keeps the fixed message', async () => {
  api.approveAIEmailDraft.mockRejectedValue({ response: { status: 500, data: { error: 'smtp.internal 535' } } });
  await approve();
  expect(await screen.findByText('Failed to approve draft.')).toBeInTheDocument();
  expect(screen.queryByText(/smtp.internal/)).not.toBeInTheDocument();
});
