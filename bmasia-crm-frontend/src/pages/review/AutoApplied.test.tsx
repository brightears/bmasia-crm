/* eslint-disable testing-library/no-node-access -- cards are found by their data attribute, as in the other review tests. */
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ReviewQueue from './ReviewQueue';
import reviewApi, { ReviewApiError, ReviewSettings } from '../../services/reviewApi';
import { makeProposal, settingsOn } from './testFixtures';
import { undoEffect, validateValue } from './reviewModel';

jest.mock('../../services/authService', () => ({
  __esModule: true,
  default: {},
  authApi: {},
}));
jest.mock('../../contexts/AuthContext', () => ({
  useAuth: () => ({
    user: { username: 'reviewer.one', role: 'Admin', is_active: true },
  }),
}));
jest.mock('../../services/reviewApi', () => {
  const actual = jest.requireActual('../../services/reviewApi');
  return {
    __esModule: true,
    ...actual,
    default: {
      getSettings: jest.fn(),
      listOpen: jest.fn(),
      list: jest.fn(),
      listAutoApplied: jest.fn(),
      undo: jest.fn(),
      get: jest.fn(),
      getContact: jest.fn(),
    },
  };
});

const api = reviewApi as jest.Mocked<typeof reviewApi>;
const canUndo: ReviewSettings = {
  ...settingsOn,
  supports: ['undo'],
  auto_apply_enabled: true,
  you_can_review: true,
  reviewing_configured: true,
};
const page = (results: ReturnType<typeof makeProposal>[]) => ({
  count: results.length,
  next: null,
  previous: null,
  results,
});
const applied = () =>
  makeProposal({
    status: 'auto_applied',
    auto_applied_at: '2026-12-20T03:00:00Z',
    applied_record_id: 'r1',
  });

const show = (settings: ReviewSettings, entry = '/review?tab=auto') => {
  api.getSettings.mockResolvedValue(settings);
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <ReviewQueue />
    </MemoryRouter>,
  );
};

const sendUndo = async (reason = 'Wrong record') => {
  fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByRole('textbox'), {
    target: { value: reason },
  });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Undo' }));
};

beforeEach(() => {
  jest.resetAllMocks();
  api.listOpen.mockResolvedValue(page([]));
  api.list.mockResolvedValue(page([]));
});

it('lists automatic changes with their evidence and undoes one with a reason', async () => {
  const p = applied();
  api.listAutoApplied.mockResolvedValue(page([p]));
  api.undo.mockResolvedValue({
    ...p,
    status: 'undone',
    undone_by_username: 'reviewer.one',
    undone_at: '2026-12-21T03:00:00Z',
    undo_note: 'Wrong record',
  });
  show(canUndo);
  expect(await screen.findByText(/our new number is/)).toBeInTheDocument();
  expect(screen.getByText(/Applied by the agent/)).toHaveTextContent('example-agent');
  await sendUndo();
  await waitFor(() => expect(api.undo).toHaveBeenCalledWith(p.id, p.seen_version, 'Wrong record'));
  expect(await screen.findByTestId('undone-line')).toHaveTextContent('Undone by reviewer.one');
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument());
});

it('says why an undo was refused and keeps the change listed', async () => {
  const p = applied();
  api.listAutoApplied.mockResolvedValue(page([p]));
  api.undo.mockRejectedValue(
    new ReviewApiError(409, 'record_changed', 'Somebody changed this since. Nothing was undone.'),
  );
  api.get.mockResolvedValue(p);
  show(canUndo);
  await sendUndo();
  expect(await screen.findByRole('alert')).toHaveTextContent('Somebody changed this since. Nothing was undone.');
  expect(api.undo).toHaveBeenCalledTimes(1);
});

it('has no tab and reads nothing on a server that cannot undo', async () => {
  show(settingsOn);
  expect(await screen.findByRole('tab', { name: /^Open/ })).toHaveAttribute('aria-selected', 'true');
  expect(screen.queryByRole('tab', { name: 'Applied automatically' })).not.toBeInTheDocument();
  expect(api.listAutoApplied).not.toHaveBeenCalled();
});

it('shows no Undo to an account that may not review, and says when the switch is off', async () => {
  api.listAutoApplied.mockResolvedValue(page([applied()]));
  show({
    ...canUndo,
    auto_apply_enabled: false,
    you_can_review: false,
    review_refusal: 'Not on the list.',
  });
  expect(await screen.findByTestId('undo-read-only')).toHaveTextContent('Not on the list.');
  expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument();
  expect(screen.getByTestId('auto-applied')).toHaveTextContent('switched off now');
});

it('says on an open card why it waits', async () => {
  api.listOpen.mockResolvedValue(
    page([
      makeProposal({
        wait_code: 'needs_click',
        wait_detail: 'Always decided by a person: the tax ID.',
      }),
    ]),
  );
  show(canUndo, '/review');
  expect(await screen.findByTestId('wait-reason')).toHaveTextContent('Always decided by a person: the tax ID.');
});

it('explains undo per kind and checks opportunity dates', () => {
  expect(undoEffect(makeProposal({ kind: 'new_contact' }))).toMatch('marked inactive, not deleted');
  expect(undoEffect(makeProposal({ kind: 'task' }))).toMatch('cancelled, not deleted');
  expect(validateValue('opportunity', 'follow_up_date', '2027-02-01')).toBeNull();
  expect(validateValue('opportunity', 'follow_up_date', '1 Feb')).toBe('Not a date.');
});
