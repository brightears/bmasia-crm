import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import ZonesUnified from './ZonesUnified';
import ZoneForm from '../components/ZoneForm';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getZones', 'getCompaniesSimple', 'getDevicesByCompany', 'updateZone'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const zone = (i: number, own: any = {}): any => ({
  id: `z-${i}`, name: `Zone ${i}`, company: 'co-1', company_name: 'Test Resort', platform: 'soundtrack', status: 'online', last_api_sync: null,
  device: null, device_name: '', notes: '', soundtrack_zone_id: '', ...own,
});
let zones: any[];

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset());
  api.getZones.mockImplementation(async ({ page = 1, page_size = 20 } = {}) => ({ count: zones.length, results: zones.slice((page - 1) * page_size, page * page_size) }));
  api.getCompaniesSimple.mockResolvedValue([{ id: 'co-2', name: 'Other Resort' }]);
  api.getDevicesByCompany.mockResolvedValue([]);
  api.updateZone.mockResolvedValue({ id: 'z-1' });
});

const show = (element: React.ReactElement, path = '/zones') => render(
  <MemoryRouter initialEntries={[path]}><Routes><Route path="/zones" element={element} /><Route path="*" element={<p>Zone page</p>} /></Routes></MemoryRouter>);

test('zones after the first 1,000 are counted and can be found', async () => {
  zones = Array.from({ length: 1005 }, (_, i) => zone(i, i === 1004 ? { name: 'Last bar', status: 'cancelled' } : {}));
  show(<ZonesUnified />, '/zones?q=last+bar');
  expect(await screen.findByText('Last bar')).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: 'Cancelled (1)' })).toBeInTheDocument();
});

test('a cancelled zone of an inactive company keeps both when it is saved', async () => {
  show(<ZoneForm mode="edit" zone={zone(1, { status: 'cancelled' })} />);
  await waitFor(() => expect(screen.getByLabelText(/^Company/)).toHaveValue('Test Resort'));
  expect(screen.getByRole('combobox', { name: /Status/ })).toHaveTextContent('Cancelled');
  fireEvent.click(screen.getByRole('button', { name: 'Update Zone' }));
  expect(await screen.findByText('Zone page')).toBeInTheDocument();
  expect(api.updateZone.mock.calls[0][1]).toMatchObject({ company: 'co-1', status: 'cancelled' });
});

test('a refusal that belongs to no field is shown', async () => {
  api.updateZone.mockRejectedValue({ response: { data: { detail: 'You may not change this zone.' } } });
  show(<ZoneForm mode="edit" zone={zone(1)} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Update Zone' }));
  expect(await screen.findByText('You may not change this zone.')).toBeInTheDocument();
});
