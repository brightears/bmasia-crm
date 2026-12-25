import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ProspectSequences from './ProspectSequences';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({ __esModule: true, default: { getProspectSequences: jest.fn(), createProspectSequence: jest.fn(), updateProspectSequence: jest.fn() } }));

// Invented data.
const api = ApiService as any;
const sequence = {
  id: 's-1', name: 'Quote follow-up', description: '', trigger_type: 'manual', target_stages: [], is_active: true, billing_entity: 'BMAsia Limited', max_enrollments_per_company: 1, stale_days_threshold: 14,
  steps: [{ id: 'a', step_number: 1, delay_days: 2, action_type: 'email', email_subject_template: 'First', email_body_template: 'Hello', ai_prompt_instructions: '', task_title_template: '', task_type: '', stage_to_set: '' }],
};
beforeEach(() => {
  api.getProspectSequences.mockReset().mockResolvedValue({ count: 1, results: [sequence] });
  api.createProspectSequence.mockReset().mockResolvedValue({});
  api.updateProspectSequence.mockReset().mockResolvedValue({});
});

test('the window says that steps cannot be saved, shows the stored ones and sends none', async () => {
  render(<MemoryRouter><ProspectSequences /></MemoryRouter>);
  fireEvent.click(await screen.findByText('Quote follow-up'));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText(/Steps cannot be added or changed here yet/)).toBeInTheDocument();
  expect(within(dialog).getByText('First')).toBeInTheDocument();
  expect(within(dialog).queryByRole('button', { name: /(Add|Remove) Step/ })).toBeNull();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save Changes' }));
  await waitFor(() => expect(api.updateProspectSequence).toHaveBeenCalled());
  expect(api.updateProspectSequence.mock.calls[0][1]).not.toHaveProperty('steps');
});

test('a new sequence, which has no steps, starts inactive', async () => {
  render(<MemoryRouter><ProspectSequences /></MemoryRouter>);
  await screen.findByText('Quote follow-up');
  fireEvent.click(screen.getByRole('button', { name: 'New Sequence' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText(/Sequence Name/), { target: { value: 'Test' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create Sequence' }));
  await waitFor(() => expect(api.createProspectSequence).toHaveBeenCalledWith(expect.objectContaining({ is_active: false })));
});
