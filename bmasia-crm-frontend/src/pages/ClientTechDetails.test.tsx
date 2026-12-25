import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ClientTechDetails from './ClientTechDetails';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getClientTechDetails', 'getClientTechDetailStats', 'getCompaniesSimple', 'getZonesByCompany', 'createClientTechDetail'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset());
  api.getClientTechDetails.mockResolvedValue({ count: 1, results: [{ id: 'd-1', company: 'co-1', company_name: 'Test Resort', outlet_name: 'Pool Bar', anydesk_id: '111 222 333', platform_type: 'bms', install_date: '2026-03-04' }] });
  api.getClientTechDetailStats.mockResolvedValue({ total_clients: 1, total_zones: 1 });
  api.getCompaniesSimple.mockResolvedValue([{ id: 'co-1', name: 'Test Resort' }]);
  api.getZonesByCompany.mockResolvedValue([]);
});
const show = () => render(<MemoryRouter initialEntries={['/tech-details']}><ClientTechDetails /></MemoryRouter>);

test('the remote access ID is in the list without opening anything, and the record opens with its dates', async () => {
  show();
  expect(await screen.findByText('111 222 333')).toBeInTheDocument();
  fireEvent.click(screen.getByText('Pool Bar'));
  expect(within(await screen.findByRole('dialog')).getByText('4 Mar 2026')).toBeInTheDocument();
});

test('typing in the search box asks the server once', async () => {
  show();
  const box = await screen.findByLabelText('Search site tech details');
  api.getClientTechDetails.mockClear();
  ['p', 'po', 'poo', 'pool'].forEach((value) => fireEvent.change(box, { target: { value } }));
  await waitFor(() => expect(api.getClientTechDetails).toHaveBeenCalledTimes(1));
  expect(api.getClientTechDetails.mock.calls[0][0]).toMatchObject({ search: 'pool', page: 1 });
});

test('a missing outlet name is said at the field and next to the buttons', async () => {
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'New Site' }));
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(api.getCompaniesSimple).toHaveBeenCalled());
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: /Company/ }));
  fireEvent.click(await screen.findByRole('option', { name: 'Test Resort' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create' }));
  expect(within(dialog).getAllByText('Outlet Name is required')).toHaveLength(2);
  expect(api.createClientTechDetail).not.toHaveBeenCalled();
});
