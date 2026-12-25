import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import RevenueDashboard from './RevenueDashboard';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({ __esModule: true, default: { getRevenueMonthly: jest.fn() } }));
const api = ApiService as any;

test('a month that lost more than it won shows a minus, and each company starts in its own currency', async () => {
  // Invented figures.
  api.getRevenueMonthly.mockResolvedValue({ months: [{ month: 1, new: { count: 1, value: 1000 }, renewal: { count: 0, value: 0 }, addon: { count: 0, value: 0 }, churn: { count: 2, value: -5000 } }] });
  render(<RevenueDashboard />);
  const january = (await screen.findByText('January')).closest('tr')!;
  expect(within(january).getByText('-THB 4,000')).toBeInTheDocument();
  fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Company' }));
  fireEvent.click(await screen.findByRole('option', { name: 'Hong Kong' }));
  await waitFor(() => expect(api.getRevenueMonthly).toHaveBeenLastCalledWith(expect.any(Number), 'USD', 'bmasia_hk'));
});
