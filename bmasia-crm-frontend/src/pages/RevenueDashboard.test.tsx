import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ThemeProvider } from '@mui/material/styles';
import { createAppTheme } from '../theme';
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

/** WCAG contrast between two "rgb(r, g, b)" or "#rrggbb" colours. */
const contrast = (one: string, other: string): number => {
  const light = [one, other].map((colour) => {
    const parts = colour.startsWith('#') ? [1, 3, 5].map((i) => parseInt(colour.slice(i, i + 2), 16)) : colour.match(/\d+/g)!.slice(0, 3).map(Number);
    const [r, g, b] = parts.map((v) => v / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }).sort((a, b) => b - a);
  return (light[0] + 0.05) / (light[1] + 0.05);
};

test.each(['light', 'dark'] as const)('%s: lost money is readable, and "THB" never stands on another line than its amount', async (mode) => {
  // Invented figures.
  api.getRevenueMonthly.mockResolvedValue({ months: [{ month: 1, new: { count: 1, value: 1000 }, renewal: { count: 0, value: 0 }, addon: { count: 0, value: 0 }, churn: { count: 2, value: -5000 } }] });
  const theme = createAppTheme(mode);
  render(<ThemeProvider theme={theme}><RevenueDashboard /></ThemeProvider>);
  const january = (await screen.findByText('January')).closest('tr')!;
  for (const amount of ['-THB 5,000', '-THB 4,000']) {
    const colour = window.getComputedStyle(within(january).getByText(amount)).color;
    expect(contrast(colour, theme.palette.background.paper)).toBeGreaterThanOrEqual(4.5);
    expect(colour).not.toBe(window.getComputedStyle(within(january).getByText('THB 1,000')).color); // still red
  }
  // The cards at the top: a minus does not get a line of its own either.
  expect(window.getComputedStyle(screen.getAllByText('-THB 5,000')[0]).whiteSpace).toBe('nowrap');
  screen.getAllByText(/THB [\d,]+$/).forEach((amount) => expect(amount.textContent).toMatch(/THB\u00a0\d/));
});
