import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import SegmentForm from './SegmentForm';
import Segments from './Segments';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getSegments', 'getSegment', 'getSegmentMembers', 'createSegment', 'updateSegment', 'duplicateSegment', 'validateSegmentFilters', 'enrollSegmentInSequence', 'getEmailSequences'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const fixed = { id: 'sg-1', name: 'Hotels', description: '', segment_type: 'static', status: 'active', filter_criteria: {}, member_count: 2, last_used_at: null, tags: '' };
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset().mockResolvedValue({}));
  api.getSegments.mockResolvedValue({ count: 2, results: [fixed, { ...fixed, id: 'sg-2', name: 'Hotels (Copy)' }] });
  api.validateSegmentFilters.mockResolvedValue({ valid: true, estimated_count: 3, preview: [] });
});
const show = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/segments" element={<Segments />} />
      <Route path="/segments/new" element={<SegmentForm />} />
      <Route path="/segments/:id/edit" element={<SegmentForm />} />
    </Routes>
  </MemoryRouter>
);
const choose = async (label: RegExp, option: string) => {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: label }));
  fireEvent.click(await screen.findByRole('option', { name: option }));
};

test('a yes or no rule is sent as a real yes or no', async () => {
  show('/segments/new');
  fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Active clients' } });
  fireEvent.click(screen.getByRole('radio', { name: /Companies/ }));
  await choose(/Field/, 'Active');
  expect(await screen.findByText('3 contacts')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  const criteria = { entity: 'company', match_type: 'all', rules: [{ field: 'is_active', operator: 'equals', value: true }] };
  expect(api.validateSegmentFilters).toHaveBeenCalledWith(criteria);
  await waitFor(() => expect(api.createSegment).toHaveBeenCalledWith(expect.objectContaining({ name: 'Active clients', segment_type: 'dynamic', filter_criteria: criteria })));
});

test('a rule without a value is not saved, because it would match every contact', async () => {
  show('/segments/new');
  fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Test' } });
  await choose(/Field/, 'Email');
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  expect(await screen.findByText('Enter a value.')).toBeInTheDocument();
  expect(api.createSegment).not.toHaveBeenCalled();
  expect(api.validateSegmentFilters).not.toHaveBeenCalled();
});

test('a fixed list shows its members, and saving leaves them alone', async () => {
  api.getSegment.mockResolvedValue(fixed);
  api.getSegmentMembers.mockResolvedValue({ count: 2, results: [{ id: 'c-1', name: 'Anna Test', company_name: 'Test Resort', email: 'anna@example.com' }] });
  show('/segments/sg-1/edit');
  expect(await screen.findByText('Anna Test')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateSegment).toHaveBeenCalledWith('sg-1', { name: 'Hotels', description: '', status: 'active', tags: '' }));
});

test('contacts the server could not add are not called already enrolled, and a second copy gets its own name', async () => {
  api.getEmailSequences.mockResolvedValue({ count: 1, results: [{ id: 's-1', name: 'Welcome', total_steps: 2 }] });
  api.enrollSegmentInSequence.mockResolvedValue({ enrolled_count: 0, skipped_count: 2, total_members: 2, errors: ['a@example.com: no', 'b@example.com: no'], sequence_name: 'Welcome' });
  show('/segments');
  fireEvent.click(await screen.findByRole('button', { name: 'Actions for Hotels' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Duplicate' }));
  expect(api.duplicateSegment).toHaveBeenCalledWith('sg-1', { name: 'Hotels (Copy 2)' });
  fireEvent.click(await screen.findByRole('button', { name: 'Actions for Hotels' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Add to automation' }));
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(within(dialog).getByRole('combobox')).not.toHaveAttribute('aria-disabled', 'true'));
  await choose(/Automation/, 'Welcome');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Add 2 contacts' }));
  expect(await within(dialog).findByText(/2 contacts could not be added/)).toBeInTheDocument();
  expect(within(dialog).queryByText(/in it already/)).not.toBeInTheDocument();
});
