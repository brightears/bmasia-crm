import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Settings from './Settings';
import Users from './Users';
import MyProfile from './MyProfile';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: 'Admin' } }) }));
jest.mock('../services/api', () => {
  const names = ['getSeasonalTriggerDates', 'createSeasonalTriggerDate', 'getUsers', 'deactivateUser', 'getMyProfile', 'updateMyProfile', 'updateSmtpSettings'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const refusal = (data: object) => Promise.reject({ response: { status: 400, data } });
const me = { id: 'u-1', username: 'alex', first_name: 'Alex', last_name: 'Demo', email: 'alex@example.com', role: 'Admin', is_active: true, date_joined: '2026-01-05T03:00:00Z' };
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset());
});
const show = (page: React.ReactElement) => render(<MemoryRouter>{page}</MemoryRouter>);

test('a holiday that is already in the list says so in the dialog', async () => {
  api.getSeasonalTriggerDates.mockResolvedValue([]);
  api.createSeasonalTriggerDate.mockImplementation(() => refusal({ non_field_errors: ['The fields holiday_type, year must make a unique set.'] }));
  show(<Settings />);
  fireEvent.click(await screen.findByRole('button', { name: 'Add Date' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('Holiday date'), { target: { value: '2027-02-06' } });
  fireEvent.change(within(dialog).getByLabelText('Send date'), { target: { value: '2027-01-20' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Add' }));
  expect(await within(dialog).findByText(/Chinese New Year 2027 is already in the list/)).toBeInTheDocument();
  expect(api.createSeasonalTriggerDate.mock.calls[0][0].year).toBe(2027);
});

test('nobody can deactivate or delete themselves, and deactivating someone else asks first', async () => {
  api.getUsers.mockResolvedValue({ count: 2, results: [me, { ...me, id: 'u-2', username: 'sam', first_name: 'Sam', email: 'sam@example.com' }] });
  api.deactivateUser.mockResolvedValue({});
  show(<Users />);
  fireEvent.click(await screen.findByRole('button', { name: 'More actions for Alex Demo' }));
  expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual(['Edit']);
  fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());

  fireEvent.click(screen.getByRole('button', { name: 'More actions for Sam Demo' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Deactivate' }));
  expect(api.deactivateUser).not.toHaveBeenCalled();
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Deactivate' }));
  await waitFor(() => expect(api.deactivateUser).toHaveBeenCalledWith('u-2'));
});

test('a refused email says why, and saving the mailbox keeps an unsaved name', async () => {
  api.getMyProfile.mockResolvedValue(me);
  api.updateMyProfile.mockImplementation(() => refusal({ email: ['Enter a valid email address.'] }));
  api.updateSmtpSettings.mockResolvedValue({});
  show(<MyProfile />);
  fireEvent.change(await screen.findByLabelText('First Name'), { target: { value: 'Alexandra' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Profile' }));
  expect(await screen.findByText('Email: Enter a valid email address.')).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText('Email Address'), { target: { value: 'alex@example.com' } });
  fireEvent.change(screen.getByLabelText('Gmail App Password'), { target: { value: 'invented' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Mailbox' }));
  await waitFor(() => expect(api.getMyProfile).toHaveBeenCalledTimes(2));
  expect(screen.getByLabelText('First Name')).toHaveValue('Alexandra');
});
