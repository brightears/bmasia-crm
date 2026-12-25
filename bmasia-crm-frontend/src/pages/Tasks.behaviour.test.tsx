import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import Tasks from './Tasks';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getTasks', 'getTask', 'getUsers', 'getCompaniesSimple', 'getOpportunities', 'getContracts', 'getContacts',
    'createTask', 'updateTask', 'deleteTask', 'addTaskComment'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const task = (id: string, own: any = {}): any => ({
  id, title: `Task ${id}`, description: 'Text', priority: 'Medium', status: 'To Do', task_type: 'Call', company: 'co-1',
  company_name: 'Test Resort', is_overdue: false, comments: [], created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', ...own,
});
let stored: any[];

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  stored = [task('1'), task('2', { status: 'On Hold', due_date: '2026-12-01T03:00:00Z', assigned_to: 'u-1', assigned_to_name: 'Ann Test' })];
  Object.values(api).forEach((fn: any) => fn.mockReset());
  api.getTasks.mockImplementation(async ({ page = 1, page_size = 20 } = {}) => ({
    count: stored.length, results: stored.slice((page - 1) * page_size, page * page_size),
  }));
  api.getTask.mockImplementation(async (id: string) => stored.find((t) => t.id === id));
  api.getUsers.mockResolvedValue({ results: [{ id: 'u-1', first_name: 'Ann', last_name: 'Test' }] });
  api.getCompaniesSimple.mockResolvedValue([{ id: 'co-1', name: 'Test Resort' }]);
  ['getOpportunities', 'getContracts', 'getContacts'].forEach((name) => api[name].mockResolvedValue({ results: [], count: 0 }));
  api.updateTask.mockImplementation(async (id: string, data: any) => ({ ...stored.find((t) => t.id === id), ...data }));
  api.deleteTask.mockResolvedValue(undefined);
});

const show = (path = '/tasks?view=list') => render(
  <MemoryRouter initialEntries={[path]}><Routes><Route path="/tasks" element={<Tasks />} /><Route path="/tasks/:id" element={<Tasks />} /></Routes></MemoryRouter>);

test('all tasks are loaded, also beyond the most the server gives at a time', async () => {
  stored = Array.from({ length: 1003 }, (_, i) => task(String(i)));
  show();
  expect(await screen.findByText(/^1003 open/)).toBeInTheDocument();
  expect(api.getTasks).toHaveBeenCalledTimes(2);
});

test('the board has a column for tasks on hold', async () => {
  show('/tasks?view=board');
  expect(within(await screen.findByRole('region', { name: 'On Hold, 1 tasks' })).getByText('Task 2')).toBeInTheDocument();
});

test('a task that cannot be saved keeps the form open with what was typed', async () => {
  api.updateTask.mockRejectedValue({ response: { data: { detail: 'Not allowed today' } } });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit Task 1' }));
  fireEvent.change(screen.getByLabelText(/Task Title/), { target: { value: 'My long text' } });
  fireEvent.click(screen.getByRole('button', { name: 'Update Task' }));
  expect(await screen.findByText('Not allowed today')).toBeInTheDocument();
  expect(screen.getByLabelText(/Task Title/)).toHaveValue('My long text');
});

test('a removed assignee and due date are removed', async () => {
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit Task 2' }));
  fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Assignee' }));
  fireEvent.click(await screen.findByRole('option', { name: 'Unassigned' }));
  fireEvent.change(screen.getByRole('group', { name: 'Due Date' }).parentElement!.querySelector('input')!, { target: { value: '' } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Update Task' })); });
  await waitFor(() => expect(api.updateTask).toHaveBeenCalledTimes(1));
  expect(api.updateTask.mock.calls[0][1]).toMatchObject({ assigned_to: null, due_date: null });
});

test('selected tasks can be moved to another status together', async () => {
  show();
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select Task 1' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Task 2' }));
  fireEvent.click(screen.getByRole('button', { name: 'Change status' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Done' }));
  await waitFor(() => expect(api.updateTask.mock.calls).toEqual([['2', { status: 'Done' }], ['1', { status: 'Done' }]].sort((a: any, b: any) => a[0] - b[0])));
});

test('deleting asks first', async () => {
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Delete Task 1' }));
  expect(api.deleteTask).not.toHaveBeenCalled();
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteTask).toHaveBeenCalledWith('1'));
});

test('a new comment and a new status show at once in the open task', async () => {
  show('/tasks/1');
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('Add a comment'), { target: { value: 'Called them' } });
  api.addTaskComment.mockImplementation(async () => {
    stored[0] = { ...stored[0], comments: [{ id: 'c-1', user_name: 'Ann Test', comment: 'Called them', created_at: '2026-12-02T00:00:00Z' }] };
  });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Add comment' }));
  expect(await within(dialog).findByText('Ann Test')).toBeInTheDocument();
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: 'Status' }));
  fireEvent.click(await screen.findByRole('option', { name: 'Done' }));
  await waitFor(() => expect(within(dialog).getByRole('combobox', { name: 'Status' })).toHaveTextContent('Done'));
});
