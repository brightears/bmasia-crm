import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ApiService from '../services/api';
import CompanyForm from './CompanyForm';
import ContactForm from './ContactForm';
import QuoteForm from './QuoteForm';
import UserForm from './UserForm';
import ZoneForm from './ZoneForm';

jest.mock('../services/api', () => ({
  __esModule: true,
  default: {
    getCompanies: jest.fn(), getCompaniesSimple: jest.fn(), getDevicesByCompany: jest.fn(), getContacts: jest.fn(), getOpportunities: jest.fn(),
    updateCompany: jest.fn(), updateUser: jest.fn(), updateZone: jest.fn(),
  },
}));

// Invented data. A field left out of a PATCH keeps its old value, so an emptied one has to be sent.
const api = ApiService as any;
beforeEach(() => {
  api.getCompanies.mockReset().mockResolvedValue({ results: [] });
  api.getCompaniesSimple.mockReset().mockResolvedValue([{ id: 'co-1', name: 'Test Resort' }]);
  ['getContacts', 'getOpportunities'].forEach(name => api[name].mockReset().mockResolvedValue({ results: [] }));
  api.getDevicesByCompany.mockReset().mockResolvedValue([{ id: 'd-1', name: 'Lobby PC', device_type: 'pc' }]);
  ['updateCompany', 'updateUser', 'updateZone'].forEach(name => api[name].mockReset().mockResolvedValue({ id: 'x' }));
});
const clear = (label: string | RegExp) => fireEvent.change(screen.getByLabelText(label), { target: { value: '' } });
const savedBy = async (method: string, button: RegExp) => {
  fireEvent.click(screen.getByRole('button', { name: button }));
  await waitFor(() => expect(api[method]).toHaveBeenCalledTimes(1));
  return api[method].mock.calls[0][1];
};

test('a phone number and note removed from a company are removed', async () => {
  const company: any = {
    id: 'co-1', name: 'Test Resort', industry: 'Hotels', country: 'Thailand', phone: '+66 2 000 0000', notes: 'Old', email: 'a@example.com',
  };
  render(<CompanyForm open company={company} onClose={jest.fn()} onSave={jest.fn()} />);
  clear('Phone Number');
  clear('Notes');
  expect(await savedBy('updateCompany', /Save|Update/)).toMatchObject({ phone: '', notes: '', email: 'a@example.com' });
});

test('a phone number removed from a user is removed', async () => {
  const user: any = { id: 'u-1', username: 'test', email: 'a@example.com', first_name: 'A', last_name: 'B', role: 'Sales', phone: '123', department: 'X', is_active: true };
  render(<UserForm open user={user} onClose={jest.fn()} onSuccess={jest.fn()} />);
  clear(/^Phone/);
  expect(await savedBy('updateUser', /Save|Update/)).toMatchObject({ phone: '', department: 'X' });
});

test('a zone can belong to any company, and "no device" removes the stored device', async () => {
  const zone: any = { id: 'z-1', company: 'co-1', name: 'Lobby', platform: 'soundtrack', status: 'pending', device: 'd-1' };
  render(<MemoryRouter><ZoneForm zone={zone} mode="edit" /></MemoryRouter>);
  await screen.findByText(/Lobby PC/);
  expect(api.getCompaniesSimple).toHaveBeenCalled();
  fireEvent.mouseDown(screen.getByText(/Lobby PC/));
  fireEvent.click((await screen.findAllByRole('option'))[0]);
  expect(await savedBy('updateZone', /Save|Update/)).toMatchObject({ device: null });
});

test.each([
  ['the devices are listed', () => Promise.resolve([{ id: 'd-1', name: 'Lobby PC', device_type: 'pc' }])],
  ['the device is not in the list', () => Promise.resolve([])],
  ['the devices cannot be loaded', () => Promise.reject(new Error('offline'))],
  ['the devices are still loading', () => new Promise(() => {})],
])('a zone saved without a change keeps its device when %s', async (_, devices) => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  api.getDevicesByCompany.mockImplementation(devices);
  const zone: any = {
    id: 'z-1', company: 'co-1', name: 'Lobby', platform: 'soundtrack', status: 'online', soundtrack_zone_id: 'st-1', device: 'd-1', device_name: 'Lobby PC', notes: 'Behind the bar',
  };
  render(<MemoryRouter><ZoneForm zone={zone} mode="edit" /></MemoryRouter>);
  await screen.findByLabelText(/Zone Name/);
  const { id, ...stored } = zone;
  expect(await savedBy('updateZone', /Save|Update/)).toEqual(stored);
});

test("a contact added on a company's page belongs to that company", () => {
  render(<ContactForm open contact={null} companies={[{ id: 'co-1', name: 'Test Resort' }] as any} onClose={jest.fn()} onSave={jest.fn()} />);
  expect(screen.getByRole('combobox', { name: /^Company/ })).toHaveValue('Test Resort');
});

test("a new quote started from a Thai company is in THB, also when the companies arrive later", async () => {
  const start: any = { company: 'co-1' };
  const quoteForm = (companies: any[]) =>
    <QuoteForm open mode="create" quote={start} companies={companies} onClose={jest.fn()} onSave={jest.fn()} />;
  const view = render(quoteForm([]));
  view.rerender(quoteForm([{ id: 'co-1', name: 'Test Resort', country: 'Thailand' }]));
  expect(await screen.findByText('THB', { selector: 'div[role="combobox"]' })).toBeInTheDocument();
});
