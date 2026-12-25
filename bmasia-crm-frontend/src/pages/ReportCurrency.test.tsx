import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import AccountsPayable from './AccountsPayable';
import BalanceSheet from './BalanceSheet';
import CashFlow from './CashFlow';
import ProfitLoss from './ProfitLoss';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: { get: jest.fn(() => Promise.reject(new Error('off'))) } }));
jest.mock('../services/api', () => ({ __esModule: true, default: { getAPAgingReport: jest.fn(() => Promise.reject(new Error('off'))) } }));

const asked: string[] = [];
beforeEach(() => {
  asked.length = 0;
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
  jest.mocked(api.getAPAgingReport).mockImplementation((currency) => {
    asked.push(`currency=${currency}`);
    return Promise.reject(new Error('off'));
  });
  global.fetch = jest.fn((url: RequestInfo | URL) => {
    asked.push(String(url));
    return Promise.resolve({ ok: false, statusText: 'off' } as Response);
  }) as typeof fetch;
});
afterEach(() => jest.restoreAllMocks());

it.each([
  ['profit and loss', ProfitLoss], ['cash flow', CashFlow], ['balance sheet', BalanceSheet], ['accounts payable', AccountsPayable],
])('%s opens in THB and never offers a mix of currencies', async (_, Page) => {
  render(<MemoryRouter><Page /></MemoryRouter>);
  const labels = await screen.findAllByText('Currency', { selector: 'label' });
  const select = labels[0].parentElement!.querySelector('[role="combobox"]')!;
  expect(select).toHaveTextContent('THB');
  fireEvent.mouseDown(select);
  expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['THB', 'USD', 'SGD']);
  fireEvent.click(screen.getByRole('option', { name: 'SGD' }));
  await waitFor(() => expect(asked[asked.length - 1]).toContain('currency=SGD'));
  expect(asked.every((url) => /currency=(THB|SGD)/.test(url))).toBe(true);
});
