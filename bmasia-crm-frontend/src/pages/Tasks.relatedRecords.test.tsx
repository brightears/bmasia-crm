// The task form as the Tasks page opens it, against lists that behave like the API: filtered by company, cut at page_size.
import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import Tasks from './Tasks';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../components/TaskKanbanBoard', () => ({ __esModule: true, default: () => null }));
jest.mock('../components/TaskListView', () => ({ __esModule: true, default: () => null }));
jest.mock('../components/TaskDetail', () => ({
  __esModule: true,
  default: ({ open, onEdit }: any) => (open ? <button onClick={onEdit}>Edit</button> : null),
}));
jest.mock('../services/api', () => ({
  __esModule: true,
  default: {
    getTasks: jest.fn(), getTask: jest.fn(), getUsers: jest.fn(), getCompaniesSimple: jest.fn(),
    getOpportunities: jest.fn(), getContracts: jest.fn(), getContacts: jest.fn(),
    createTask: jest.fn(), updateTask: jest.fn(),
  },
}));

const api = ApiService as any;
const never = () => new Promise(() => {});
const listOf = (own: (id: string, company: string) => any, prefix: string) => {
  const all = [
    ...Array.from({ length: 1000 }, (_, i) => own(`${prefix}-other-${i}`, 'co-other')),
    own(`${prefix}-stored`, 'co-1'), own(`${prefix}-second`, 'co-1'), own(`${prefix}-elsewhere`, 'co-2'),
  ];
  return async ({ company, page_size = 20 }: any = {}) => {
    const matching = all.filter((record) => !company || record.company === company);
    return { results: matching.slice(0, page_size), count: matching.length };
  };
};
const opportunities = listOf((id, company) => ({ id, company, name: id }), 'opp');
const contracts = listOf((id, company) => ({ id, company, contract_number: id }), 'ct');
const contacts = listOf((id, company) => ({ id, company, name: id }), 'person');
const task = {
  id: 'task-1', title: 'Call the test resort', description: '', priority: 'Medium', status: 'To Do', task_type: 'Call',
  company: 'co-1', company_name: 'First Test Resort',
  related_opportunity: 'opp-stored', related_opportunity_name: 'opp-stored',
  related_contract: 'ct-stored', related_contract_number: 'ct-stored',
  related_contact: 'person-stored', related_contact_name: 'person-stored',
};
const links = [
  ['Related Opportunity', 'related_opportunity', 'opp'],
  ['Related Contract', 'related_contract', 'ct'],
  ['Related Contact', 'related_contact', 'person'],
];

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  api.getTasks.mockReset().mockResolvedValue({ results: [task] });
  api.getTask.mockReset().mockResolvedValue(task);
  api.getUsers.mockReset().mockResolvedValue({ results: [] });
  api.getCompaniesSimple.mockReset().mockResolvedValue([
    { id: 'co-1', name: 'First Test Resort' }, { id: 'co-2', name: 'Second Test Resort' },
  ]);
  api.getOpportunities.mockReset().mockImplementation(opportunities);
  api.getContracts.mockReset().mockImplementation(contracts);
  api.getContacts.mockReset().mockImplementation(contacts);
  api.createTask.mockReset().mockResolvedValue(task);
  api.updateTask.mockReset().mockResolvedValue(task);
});
afterEach(() => jest.restoreAllMocks());

const renderAt = (url: string) => render(
  <MemoryRouter initialEntries={[url]}>
    <Routes>
      <Route path="/tasks" element={<Tasks />} />
      <Route path="/tasks/:id" element={<Tasks />} />
    </Routes>
  </MemoryRouter>
);
const select = (label: string) => screen.getAllByText(label, { selector: 'label' })[0].parentElement!
  .querySelector('[role="combobox"], [role="button"]')!;
const openForEditing = async () => {
  renderAt('/tasks/task-1');
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
  await screen.findByRole('button', { name: 'Update Task' });
  await waitFor(() => expect(select('Company')).toHaveTextContent('First Test Resort'));
};
const choose = async (label: string, option: string) => {
  fireEvent.mouseDown(select(label));
  fireEvent.click(await screen.findByRole('option', { name: option }));
  await waitFor(() => expect(screen.queryByRole('listbox')).not.toBeInTheDocument());
};
// What the request carries: JSON leaves out undefined, and the API then keeps the stored value.
const saved = async () => {
  fireEvent.click(screen.getByRole('button', { name: 'Update Task' }));
  await waitFor(() => expect(api.updateTask).toHaveBeenCalledTimes(1));
  return JSON.parse(JSON.stringify(api.updateTask.mock.calls[0][1]));
};
const stored = { related_opportunity: 'opp-stored', related_contract: 'ct-stored', related_contact: 'person-stored' };

test.each(links)('%s: a stored record beyond the first 1,000 is shown, and the company\'s others can be chosen', async (label, field, prefix) => {
  await openForEditing();
  await waitFor(() => expect(select(label)).toHaveTextContent(`${prefix}-stored`));
  await choose(label, `${prefix}-second`);
  fireEvent.mouseDown(select(label));
  expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['None', `${prefix}-stored`, `${prefix}-second`]);
  fireEvent.click(screen.getByRole('option', { name: `${prefix}-second` }));
  expect(await saved()).toMatchObject({ ...stored, [field]: `${prefix}-second` });
});

test.each([
  ['are still loading', never],
  ['cannot be loaded', () => Promise.reject(new Error('offline'))],
])('stored records are shown and kept while the lists %s', async (_, answer) => {
  [api.getOpportunities, api.getContracts, api.getContacts].forEach((call) => call.mockImplementation(answer));
  await openForEditing();
  links.forEach(([label, , prefix]) => expect(select(label)).toHaveTextContent(`${prefix}-stored`));
  expect(await saved()).toMatchObject(stored);
});

test('a list that cannot be loaded says so', async () => {
  api.getContracts.mockRejectedValue(new Error('offline'));
  await openForEditing();
  expect(await screen.findByText("The company's contracts could not be loaded.")).toBeInTheDocument();
  expect(screen.queryByText(/contacts could not be loaded/)).not.toBeInTheDocument();
});

test.each(links)('%s: "None" removes the stored record', async (label, field) => {
  await openForEditing();
  await choose(label, 'None');
  expect(await saved()).toMatchObject({ ...stored, [field]: null });
});

test('picking another company removes the old records and offers the new company\'s', async () => {
  await openForEditing();
  await choose('Company', 'Second Test Resort');
  await choose('Related Contract', 'ct-elsewhere');
  expect(await saved()).toMatchObject({
    company: 'co-2', related_opportunity: null, related_contract: 'ct-elsewhere', related_contact: null,
  });
});

test('a new task opened from a company page offers that company\'s records', async () => {
  renderAt('/tasks?new=true&type=call&company=co-1');
  await screen.findByRole('button', { name: 'Create Task' });
  await choose('Related Contact', 'person-second');
  fireEvent.change(screen.getByLabelText(/Task Title/), { target: { value: 'Say hello' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create Task' }));
  await waitFor(() => expect(api.createTask).toHaveBeenCalledTimes(1));
  expect(api.createTask.mock.calls[0][0]).toMatchObject({ company: 'co-1', related_contact: 'person-second' });
});
