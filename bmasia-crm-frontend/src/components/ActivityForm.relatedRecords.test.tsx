import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ActivityForm from './ActivityForm';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({
  __esModule: true,
  default: {
    getOpportunities: jest.fn(), getContacts: jest.fn(),
    createOpportunityActivity: jest.fn(), updateOpportunityActivity: jest.fn(),
  },
}));

const api = ApiService as any;
const noop = () => {};
const page = (all: any[]) => async ({ company, page_size = 20 }: any = {}) => {
  const matching = all.filter((record) => !company || record.company === company);
  return { results: matching.slice(0, page_size), count: matching.length };
};
const person = (id: string, company: string) => ({ id, company, name: id, title: 'Manager' });
const deal = (id: string, company: string) => ({ id, company, name: id, company_name: company });
const contacts = [
  ...Array.from({ length: 25 }, (_, i) => person(`person-${i}`, 'co-1')), person('person-stored', 'co-1'), person('person-elsewhere', 'co-2'),
];
const opportunities = [
  ...Array.from({ length: 150 }, (_, i) => deal(`deal-${i}`, 'co-1')), deal('deal-stored', 'co-1'), deal('deal-elsewhere', 'co-2'),
];
const opportunity = opportunities[150] as any;
const activity = {
  id: 'act-1', opportunity: 'deal-stored', contact: 'person-stored', contact_name: 'person-stored', activity_type: 'Call',
  subject: 'Test call', description: '', date: '2026-10-01T03:00:00Z', completed: false,
} as any;

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  api.getContacts.mockReset().mockImplementation(page(contacts));
  api.getOpportunities.mockReset().mockImplementation(page(opportunities));
  api.createOpportunityActivity.mockReset().mockResolvedValue(activity);
  api.updateOpportunityActivity.mockReset().mockResolvedValue(activity);
});
afterEach(() => jest.restoreAllMocks());

const edit = (props: any = {}) => render(<ActivityForm open mode="edit" activity={activity} onClose={noop} onSave={noop} {...props} />);
const contact = () => screen.getByLabelText('Contact');
const choose = async (input: HTMLElement, name: string) => {
  act(() => input.focus());
  fireEvent.mouseDown(input);
  fireEvent.change(input, { target: { value: name } });
  fireEvent.click(await screen.findByRole('option', { name: new RegExp(`^${name} `) }));
};
const saved = async (button = 'Update Activity', call = api.updateOpportunityActivity) => {
  fireEvent.click(screen.getByRole('button', { name: button }));
  await waitFor(() => expect(call).toHaveBeenCalledTimes(1));
  return JSON.parse(JSON.stringify(call.mock.calls[0][call.mock.calls[0].length - 1]));
};

test('a new activity offers every contact of the opportunity\'s company', async () => {
  render(<ActivityForm open mode="create" opportunity={opportunity} onClose={noop} onSave={noop} />);
  await waitFor(() => expect(api.getContacts).toHaveBeenCalled());
  await choose(contact(), 'person-stored');
  fireEvent.change(screen.getByLabelText(/Subject/), { target: { value: 'Test call' } });
  expect(await saved('Log Activity', api.createOpportunityActivity)).toMatchObject({ opportunity: 'deal-stored', contact: 'person-stored' });
});

test.each([
  ['are still loading', () => new Promise(() => {})],
  ['cannot be loaded', () => Promise.reject(new Error('offline'))],
])('the stored contact is shown and kept while the contacts %s', async (_, answer) => {
  api.getContacts.mockImplementation(answer);
  edit({ opportunity });
  await waitFor(() => expect(contact()).toHaveValue('person-stored'));
  expect((await saved()).contact).toBe('person-stored');
});

test('contacts that cannot be loaded are reported', async () => {
  api.getContacts.mockRejectedValue(new Error('offline'));
  edit({ opportunity });
  expect(await screen.findByText("The company's contacts could not be loaded.")).toBeInTheDocument();
});

test('clearing the contact removes it', async () => {
  edit({ opportunity });
  await waitFor(() => expect(contact()).toHaveValue('person-stored (Manager)'));
  fireEvent.change(contact(), { target: { value: '' } });
  expect((await saved()).contact).toBeNull();
});

test('without a given opportunity, one beyond the first 100 and its company\'s contacts are offered', async () => {
  edit();
  await waitFor(() => expect(screen.getByLabelText('Opportunity *')).toHaveValue('deal-stored - co-1'));
  await waitFor(() => expect(contact()).toHaveValue('person-stored (Manager)'));
  await choose(screen.getByLabelText('Opportunity *'), 'deal-elsewhere');
  expect(contact()).toHaveValue('');
  await choose(contact(), 'person-elsewhere');
  expect(await saved()).toMatchObject({ opportunity: 'deal-elsewhere', contact: 'person-elsewhere' });
});

test('without a given opportunity, the stored one stays while the opportunities are loading', async () => {
  api.getOpportunities.mockImplementation(() => new Promise(() => {}));
  edit();
  await waitFor(() => expect(screen.getByLabelText('Opportunity *')).toHaveValue('Selected opportunity'));
  expect(await saved()).toMatchObject({ opportunity: 'deal-stored', contact: 'person-stored' });
});
