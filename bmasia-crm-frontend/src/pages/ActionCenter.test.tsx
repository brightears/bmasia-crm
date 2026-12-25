import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ActionCenter, { countByKind, mostUrgentFirst, recordPath, rowsToShow } from './ActionCenter';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { first_name: 'Alex' } }) }));
jest.mock('../components/NeedsFixingCard', () => ({ __esModule: true, default: () => <div>needs fixing card</div> }));
jest.mock('../services/api', () => ({ __esModule: true, default: { getActionCenterItems: jest.fn() } }));

const api = ApiService as any;

const item = (type: string, id: string, title: string, extra: any = {}) => ({
  id,
  type,
  urgency: 'overdue',
  title,
  subtitle: 'Lumen Bay Resort & Spa',
  contact_name: null,
  contact_email: null,
  contact_phone: null,
  time_context: '2 days overdue',
  priority: 'Medium',
  amount: null,
  currency: null,
  link_url: `/${type}s`,
  link_id: id,
  meta: {},
  ...extra,
});

it('maps every row type to the record itself', () => {
  expect(recordPath({ type: 'contract', link_id: 'c1', link_url: '/contracts' })).toBe('/contracts/c1');
  expect(recordPath({ type: 'opportunity', link_id: 'o1', link_url: '/opportunities' })).toBe('/opportunities/o1');
  expect(recordPath({ type: 'task', link_id: 't1', link_url: '/tasks' })).toBe('/tasks/t1');
  expect(recordPath({ type: 'invoice', link_id: 'i1', link_url: '/invoices' })).toBe('/invoices?open=i1');
  expect(recordPath({ type: 'task', link_id: '', link_url: '/tasks' })).toBe('/tasks');
});

it('renders rows as links to their records, amounts in the shared format, and the card', async () => {
  api.getActionCenterItems.mockResolvedValue({
    items: [
      item('task', 't1', 'Call back the GM'),
      item('invoice', 'i1', 'Invoice TH-IV26001', { amount: 108000, currency: 'THB' }),
      item('contract', 'c1', 'Contract TH-CT26001', { urgency: 'upcoming', meta: { auto_renew: false } }),
    ],
    summary: { overdue_count: 2, today_count: 0, upcoming_count: 1, expiring_count: 1 },
  });
  render(
    <MemoryRouter>
      <ActionCenter />
    </MemoryRouter>
  );
  expect(await screen.findByRole('link', { name: /Call back the GM/ })).toHaveAttribute('href', '/tasks/t1');
  expect(screen.getByRole('link', { name: /Invoice TH-IV26001/ })).toHaveAttribute('href', '/invoices?open=i1');
  expect(screen.getByRole('link', { name: /Contract TH-CT26001/ })).toHaveAttribute('href', '/contracts/c1');
  expect(screen.getByText('THB 108,000')).toBeInTheDocument();
  expect(screen.getByText('needs fixing card')).toBeInTheDocument();
});

it('keeps the card when Today itself fails to load', async () => {
  api.getActionCenterItems.mockRejectedValue(new Error('Network Error'));
  render(
    <MemoryRouter>
      <ActionCenter />
    </MemoryRouter>
  );
  expect(await screen.findByText(/Could not load today's items/)).toBeInTheDocument();
  expect(screen.getByText('needs fixing card')).toBeInTheDocument();
});

it('puts the most urgent first: priority, then the longest overdue or the soonest due', () => {
  const row = (priority: string, time_context: string, urgency = 'overdue') => ({ priority, time_context, urgency }) as any;
  expect(mostUrgentFirst([row('Low', '9 days overdue'), row('High', '32 days overdue'), row('Urgent', '1 day overdue'), row('High', '40 days overdue')]).map((r) => r.time_context))
    .toEqual(['1 day overdue', '40 days overdue', '32 days overdue', '9 days overdue']);
  expect(mostUrgentFirst([row('Medium', 'Due in 3 days', 'today'), row('Medium', 'Due tomorrow', 'today'), row('Medium', 'Due today', 'today')]).map((r) => r.time_context))
    .toEqual(['Due today', 'Due tomorrow', 'Due in 3 days']);
});

it('counts and names the rows it does not show, and shows them on request', async () => {
  const tasks = Array.from({ length: 9 }, (_, i) => item('task', `t${i}`, `Task ${i}`, { priority: 'High' }));
  const invoices = [item('invoice', 'i1', 'Invoice A'), item('invoice', 'i2', 'Invoice B')];
  api.getActionCenterItems.mockResolvedValue({ items: [...invoices, ...tasks], summary: { overdue_count: 11, today_count: 0, upcoming_count: 0, expiring_count: 0 } });
  render(<MemoryRouter><ActionCenter /></MemoryRouter>);
  // Both invoices keep a place although every task has a higher priority.
  const more = await screen.findByRole('button', { name: 'Show 3 More: 3 tasks' });
  expect(screen.getByText('Invoice A')).toBeInTheDocument();
  expect(screen.queryByText('Task 8')).toBeNull();
  fireEvent.click(more);
  expect(screen.getByText('Task 8')).toBeInTheDocument();
  expect(screen.getAllByRole('link')).toHaveLength(11);
  expect(countByKind([{ type: 'contract' }] as any)).toBe('1 contract');
});

it('keeps places for the most urgent rows of every kind, then fills up by priority', () => {
  const rows = (type: string, n: number) => Array.from({ length: n }, (_, i) => ({ type, id: `${type}${i}` })) as any[];
  const ids = (shown: any[]) => shown.map((r) => r.id);
  // Sorted as the page sorts them: all tasks before all invoices before all opportunities.
  const sorted = [...rows('task', 31), ...rows('invoice', 24), ...rows('opportunity', 14)];
  expect(ids(rowsToShow(sorted))).toEqual(['task0', 'task1', 'task2', 'task3', 'invoice0', 'invoice1', 'opportunity0', 'opportunity1']);
  expect(ids(rowsToShow([...rows('task', 31), ...rows('contract', 1)]))).toEqual(['task0', 'task1', 'task2', 'task3', 'task4', 'task5', 'task6', 'contract0']);
  const five = ['task', 'invoice', 'opportunity', 'contract', 'addendum'];
  const shown = rowsToShow(five.flatMap((type) => rows(type, 9)));
  expect(shown).toHaveLength(8);
  expect(new Set(shown.map((r: any) => r.type)).size).toBe(5);
});
