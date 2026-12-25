import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import Tickets from './Tickets';
import TicketForm from './TicketForm';
import ApiService from '../services/api';
import { assignTicket } from '../utils/tickets';

jest.mock('react-quill-new', () => ({
  __esModule: true,
  default: ({ value, onChange }: any) => <textarea aria-label="Editor" value={value} onChange={(e) => onChange(e.target.value)} />,
}));
jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getTickets', 'getUsers', 'assignTicket', 'deleteTicket', 'getCompaniesSimple', 'getZones', 'getContacts', 'createTicket', 'updateTicket'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const tickets = Array.from({ length: 60 }, (_, i) => ({
  id: `t-${i + 1}`, ticket_number: `T-${i + 1}`, subject: `Subject ${i + 1}`, company_name: 'Test Resort', status: 'new', priority: 'low',
  category: 'general', assigned_to: null, assigned_to_name: null, created_at: '2026-12-01T00:00:00Z', is_overdue: false,
}));

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset());
  // As the server does it: page and page_size, 20 when nothing is said.
  api.getTickets.mockImplementation(async ({ page = 1, page_size = 20 } = {}) => ({
    count: tickets.length, results: tickets.slice((page - 1) * page_size, page * page_size),
  }));
  api.getUsers.mockResolvedValue({ results: [{ id: 'u-1', username: 'ann', first_name: 'Ann', last_name: 'Test' }] });
  api.getCompaniesSimple.mockResolvedValue([{ id: 'co-1', name: 'Test Resort' }]);
  ['getZones', 'getContacts'].forEach((name) => api[name].mockResolvedValue({ results: [], count: 0 }));
  api.assignTicket.mockResolvedValue({});
});

const show = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/tickets" element={<Tickets />} />
      <Route path="/tickets/new" element={<TicketForm />} />
      <Route path="/tickets/:id" element={<p>Ticket page</p>} />
    </Routes>
  </MemoryRouter>
);

test('the second page shows the next tickets', async () => {
  show('/tickets');
  expect(await screen.findByText('Subject 25')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Go to next page' }));
  expect(await screen.findByText('Subject 26')).toBeInTheDocument();
  expect(screen.queryByText('Subject 1')).not.toBeInTheDocument();
});

test('a filter starts at the first page', async () => {
  show('/tickets?page=2');
  await screen.findByText('Subject 26');
  fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Show' }));
  fireEvent.click(await screen.findByRole('option', { name: 'Unassigned' }));
  await waitFor(() => expect(api.getTickets).toHaveBeenLastCalledWith({ page: 1, page_size: 25, unassigned: 'true' }));
});

test('"Assign" in the row menu assigns the ticket', async () => {
  show('/tickets');
  fireEvent.click(await screen.findByRole('button', { name: 'More actions for T-1' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Assign' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: 'Assignee' }));
  fireEvent.click(await screen.findByRole('option', { name: 'Ann Test' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.assignTicket).toHaveBeenCalledWith('t-1', 'u-1'));
});

test('a second click on "Create Ticket" does not create a second ticket', async () => {
  api.createTicket.mockResolvedValue({ id: 't-99' });
  show('/tickets/new?company=co-1');
  fireEvent.change(await screen.findByLabelText(/Subject/), { target: { value: 'No sound' } });
  fireEvent.change(screen.getByLabelText('Editor'), { target: { value: '<p>Since morning</p>' } });
  await waitFor(() => expect(screen.getByLabelText(/^Company/)).toHaveValue('Test Resort'));
  const create = screen.getByRole('button', { name: 'Create Ticket' });
  fireEvent.click(create);
  fireEvent.click(create);
  expect(await screen.findByText('Ticket page')).toBeInTheDocument();
  expect(api.createTicket).toHaveBeenCalledTimes(1);
});

test('giving a ticket in progress to someone else keeps it in progress', async () => {
  await assignTicket({ id: 't-1', status: 'in_progress' }, 'u-1');
  expect(api.updateTicket).toHaveBeenCalledWith('t-1', { assigned_to: 'u-1' });
  expect(api.assignTicket).not.toHaveBeenCalled();
});
