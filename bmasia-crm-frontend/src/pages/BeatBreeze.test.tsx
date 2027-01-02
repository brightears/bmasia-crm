import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import BeatBreeze from './BeatBreeze';
import { buildNavGroups, useBeatBreezeAvailable } from '../components/navigation';
import ApiService from '../services/api';
import * as service from '../services/beatBreeze';

jest.mock('../services/api', () => ({ __esModule: true, default: { getCompaniesSimple: jest.fn() } }));
jest.mock('../services/beatBreeze', () => ({
  getBeatBreezeStatus: jest.fn(), getBeatBreezeAccounts: jest.fn(), getBeatBreezeChanges: jest.fn(), getOnlyInCrm: jest.fn(),
  linkBeatBreezeAccount: jest.fn(), unlinkBeatBreezeAccount: jest.fn(), createClientFromBeatBreeze: jest.fn(),
}));
const api = service as jest.Mocked<typeof service>;

// Invented data.
const cafe: service.BeatBreezeAccount = {
  id: 'a-1', name: 'Example Cafe', origin_label: 'Self sign-up', is_self_signup: true, country: 'Thailand', owner_name: 'Bo Example',
  owner_email: 'owner@cafe.example', signed_up_at: '2027-01-02T04:30:00Z', state: 'trial', plan: 'subscription', ends_on: null,
  music_stops_on: null, zones_allowed: null, zones_set_up: 1, crm: null, suggestions: [],
};
const hotel: service.BeatBreezeAccount = {
  ...cafe, id: 'a-2', name: 'Example Riverside Hotel', origin_label: 'Created by our team', is_self_signup: false, state: 'live', plan: 'contract',
  ends_on: '2027-01-14', music_stops_on: '2027-01-21', zones_allowed: 2, zones_set_up: 2,
  crm: {
    companies: [{ id: 'c-1', name: 'Example Riverside Hotel' }], contract: { number: 'EX-1', status: 'Active', starts_on: '2027-01-14', ends_on: '2028-01-13' },
    pending: null, other_contracts: 0, zones: 2, zones_source: '', shared_with: 0, product_unsure: false,
    differences: [{ kind: 'crm_later', level: 'high', text: 'The CRM contract runs until 13 Jan 2028, but the music in Beat Breeze stops on 21 Jan 2027.' }],
  },
};
const status: service.BeatBreezeStatus = {
  enabled: true, completed_at: '2027-01-02T05:00:00Z', stale: false, can_decide: true,
  counts: { signups: 1, unlinked: 3, differences: 1, linked: 4, only_in_crm: 2 },
};

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).filter(jest.isMockFunction).forEach((fn) => fn.mockReset());
  api.getBeatBreezeStatus.mockResolvedValue(status);
  api.getBeatBreezeAccounts.mockImplementation(async (view) => ({ count: 1, results: [view === 'differences' ? hotel : cafe] }));
  (ApiService.getCompaniesSimple as jest.Mock).mockResolvedValue([{ id: 'c-9', name: 'Example Bakery' }]);
});

const open = (address = '/beat-breeze') => render(<MemoryRouter initialEntries={[address]}><BeatBreeze /></MemoryRouter>);

test('opens on the new sign-ups, marked as such', async () => {
  open();
  const row = (await screen.findByText('Example Cafe')).closest('tr') as HTMLElement;
  expect(within(row).getByText('Self sign-up')).toBeInTheDocument();
  expect(within(row).getByText('Card subscription, on trial')).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: 'New sign-ups (1)' })).toHaveAttribute('aria-selected', 'true');
});

test('a difference says what is wrong and links to the client', async () => {
  open('/beat-breeze?tab=differences');
  expect(await screen.findByText(/stops on 21 Jan 2027/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Example Riverside Hotel' })).toHaveAttribute('href', '/companies/c-1');
  expect(screen.getByText('Music stops 21 Jan 2027')).toBeInTheDocument();
});

test('makes a client from a sign-up and shows why it was refused', async () => {
  api.createClientFromBeatBreeze.mockRejectedValueOnce({ response: { status: 409, data: { detail: 'There is already a client called Example Cafe.' } } })
    .mockResolvedValueOnce(cafe);
  open();
  fireEvent.click(await screen.findByRole('button', { name: 'Link Example Cafe' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create client' }));
  expect(await within(dialog).findByText(/already a client called/)).toBeInTheDocument();
  fireEvent.change(within(dialog).getByRole('textbox', { name: 'Name of the new client' }), { target: { value: 'Example Cafe Siam' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Create client' }));
  await waitFor(() => expect(api.createClientFromBeatBreeze).toHaveBeenLastCalledWith('a-1', 'Example Cafe Siam'));
  expect(await screen.findByText('Example Cafe Siam is now a client')).toBeInTheDocument();
  await waitFor(() => expect(api.getBeatBreezeAccounts).toHaveBeenCalledTimes(2));
});

test('a suggestion is chosen already, and linking uses it', async () => {
  api.getBeatBreezeAccounts.mockResolvedValue({ count: 1, results: [{ ...cafe, suggestions: [{ id: 'c-9', name: 'Example Bakery', why: 'same email' }] }] });
  api.linkBeatBreezeAccount.mockResolvedValue(cafe);
  open();
  fireEvent.click(await screen.findByRole('button', { name: 'Link Example Cafe' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('Suggested: Example Bakery (same email)')).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Link' }));
  await waitFor(() => expect(api.linkBeatBreezeAccount).toHaveBeenCalledWith('a-1', 'c-9'));
});

test('unlinking asks first', async () => {
  api.unlinkBeatBreezeAccount.mockResolvedValue(hotel);
  open('/beat-breeze?tab=differences');
  fireEvent.click(await screen.findByRole('button', { name: 'Unlink Example Riverside Hotel' }));
  expect(api.unlinkBeatBreezeAccount).not.toHaveBeenCalled();
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Unlink' }));
  await waitFor(() => expect(api.unlinkBeatBreezeAccount).toHaveBeenCalledWith('a-2', 'c-1'));
});

test('an old report and a failed load are said, and who may not link sees no buttons', async () => {
  api.getBeatBreezeStatus.mockResolvedValue({ ...status, stale: true, can_decide: false });
  api.getBeatBreezeAccounts.mockRejectedValueOnce({ response: { status: 500 } });
  open();
  expect(await screen.findByText(/has sent no complete report since/)).toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('Example Cafe')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Link/ })).not.toBeInTheDocument();
});

const Probe = () => {
  useBeatBreezeAvailable(true, api.getBeatBreezeStatus);
  return <p>{buildNavGroups(0).some((g) => g.items.some((i) => i.path === '/beat-breeze')) ? 'shown' : 'hidden'}</p>;
};

test('the menu has the page only while the link is switched on', async () => {
  const { unmount } = render(<Probe />);
  expect(await screen.findByText('shown')).toBeInTheDocument();
  unmount();
  api.getBeatBreezeStatus.mockResolvedValue({ enabled: false });
  render(<Probe />);
  await waitFor(() => expect(api.getBeatBreezeStatus).toHaveBeenCalledTimes(2));
  expect(screen.getByText('hidden')).toBeInTheDocument();
});
