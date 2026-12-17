import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import TicketForm from './TicketForm';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({
  __esModule: true,
  default: {
    getCompaniesSimple: jest.fn(), getUsers: jest.fn(), getContacts: jest.fn(), getZones: jest.fn(),
    getTicket: jest.fn(), updateTicket: jest.fn(), createTicket: jest.fn(),
  },
}));

const api = ApiService as any;
const person = (id: string, company: string) => ({ id, company, name: id, email: `${id}@example.com` });
const contacts = [
  ...Array.from({ length: 25 }, (_, i) => person(`person-${i}`, 'co-1')),
  person('person-stored', 'co-1'), person('person-last', 'co-1'), person('person-elsewhere', 'co-2'),
];
const contactPage = async ({ company, page_size = 20 }: any = {}) => {
  const matching = contacts.filter((c) => !company || c.company === company);
  return { results: matching.slice(0, page_size), count: matching.length };
};
const ticket = {
  id: 'ticket-1', company: 'co-1', company_name: 'First Test Resort', contact: 'person-stored', contact_name: 'person-stored',
  subject: 'No sound', description: '<p>No sound in the lobby</p>', priority: 'medium', category: 'technical',
  assigned_to: null, due_date: null, tags: '', zone: null,
};

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  api.getCompaniesSimple.mockReset().mockResolvedValue([
    { id: 'co-1', name: 'First Test Resort' }, { id: 'co-2', name: 'Second Test Resort' },
  ]);
  api.getUsers.mockReset().mockResolvedValue({ results: [] });
  api.getZones.mockReset().mockResolvedValue({ results: [] });
  api.getContacts.mockReset().mockImplementation(contactPage);
  api.getTicket.mockReset().mockResolvedValue(ticket);
  api.updateTicket.mockReset().mockResolvedValue(ticket);
});
afterEach(() => jest.restoreAllMocks());

const openForEditing = async () => {
  render(
    <MemoryRouter initialEntries={['/tickets/ticket-1/edit']}>
      <Routes>
        <Route path="/tickets/:id/edit" element={<TicketForm />} />
        <Route path="*" element={null} />
      </Routes>
    </MemoryRouter>
  );
  await screen.findByDisplayValue('No sound');
};
const contact = () => screen.getAllByText('Contact', { selector: 'label' })[0].parentElement!.querySelector('[role="combobox"]')!;
const choose = async (name: string | RegExp) => {
  fireEvent.mouseDown(contact());
  fireEvent.click(await screen.findByRole('option', { name }));
};
const saved = async () => {
  fireEvent.click(screen.getAllByRole('button', { name: 'Update Ticket' })[0]);
  await waitFor(() => expect(api.updateTicket).toHaveBeenCalledTimes(1));
  return api.updateTicket.mock.calls[0][1];
};

test('a stored contact beyond the first 20 is shown, and every contact of the company can be chosen', async () => {
  await openForEditing();
  await waitFor(() => expect(contact()).toHaveTextContent('person-stored (person-stored@example.com)'));
  await choose(/^person-last/);
  expect((await saved()).contact).toBe('person-last');
});

test.each([
  ['are still loading', () => new Promise(() => {})],
  ['cannot be loaded', () => Promise.reject(new Error('offline'))],
])('the stored contact is shown and kept while the contacts %s', async (_, answer) => {
  api.getContacts.mockImplementation(answer);
  await openForEditing();
  expect(contact()).toHaveTextContent('person-stored');
  expect((await saved()).contact).toBe('person-stored');
});

test('contacts that cannot be loaded are reported', async () => {
  api.getContacts.mockRejectedValue(new Error('offline'));
  await openForEditing();
  expect(await screen.findByText("The company's contacts could not be loaded.")).toBeInTheDocument();
});

test('"None" removes the contact', async () => {
  await openForEditing();
  await choose('None');
  expect((await saved()).contact).toBeNull();
});

test('the stored company is shown, and picking another one clears the contact', async () => {
  await openForEditing();
  const company = screen.getByLabelText(/^Company/);
  await waitFor(() => expect(company).toHaveValue('First Test Resort'));
  fireEvent.mouseDown(company);
  fireEvent.click(await screen.findByRole('option', { name: 'Second Test Resort' }));
  expect(contact()).not.toHaveTextContent('person-stored');
  await choose(/^person-elsewhere/);
  expect(await saved()).toMatchObject({ company: 'co-2', contact: 'person-elsewhere' });
});
