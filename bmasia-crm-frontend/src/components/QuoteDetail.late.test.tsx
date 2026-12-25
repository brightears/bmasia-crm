// The quote window over the quotes list: one quote after the other. Invented data only.
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import QuoteDetail from './QuoteDetail';
import ApiService from '../services/api';
import { inTestTime } from '../utils/testTime';

inTestTime();

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({ __esModule: true, default: { getQuote: jest.fn(), getCompany: jest.fn(), getEmailLogs: jest.fn(), sendQuoteEmail: jest.fn(), acceptQuote: jest.fn(), rejectQuote: jest.fn() } }));

const api = ApiService as any;
const quote = (n: number): any => ({
  id: `q-${n}`, quote_number: `Q-TEST-${n}`, company: `co-${n}`, company_name: `Hotel ${n}`, status: 'Draft', currency: 'THB', subtotal: 100,
  tax_amount: 0, discount_amount: 0, total_value: 100, line_items: [], activities: [], valid_from: '2026-11-01', valid_until: '2026-12-01',
});
const answers: Record<string, { resolve: (value: any) => void; reject: (error: any) => void }> = {};
beforeEach(() => {
  api.getQuote.mockReset().mockImplementation((id: string) => new Promise((resolve, reject) => { answers[id] = { resolve, reject }; }));
  api.getEmailLogs.mockReset().mockResolvedValue([]);
  api.getCompany.mockReset().mockImplementation(async (id: string) => ({
    contacts: [{ id, name: id, email: `${id}@example.com`, is_active: true, contact_type: 'Primary', receives_quote_emails: true }],
  }));
});
const detail = (n: number) => <MemoryRouter><QuoteDetail open quote={quote(n)} onClose={jest.fn()} onQuoteUpdate={jest.fn()} /></MemoryRouter>;

test('an answer for the quote before does not replace the one that is open', async () => {
  const { rerender } = render(detail(1));
  rerender(detail(2));
  await act(async () => { answers['q-2'].resolve(quote(2)); });
  await act(async () => { answers['q-1'].resolve(quote(1)); });
  expect(screen.queryByText(/Q-TEST-1/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /Send Quote/ }));
  expect((await screen.findAllByRole('checkbox', { name: /co-2@example.com/ }))[0]).toBeChecked();
});

test('when a quote cannot be loaded, the one before is not offered for sending in its place', async () => {
  const { rerender } = render(detail(1));
  await act(async () => { answers['q-1'].resolve(quote(1)); });
  expect(screen.getByRole('button', { name: /Send Quote/ })).toBeEnabled();
  rerender(detail(2));
  expect(screen.queryByText(/Q-TEST-1/)).toBeNull();
  await act(async () => { answers['q-2'].reject(new Error('Network Error')); });
  expect(screen.queryByRole('button', { name: /Send Quote/ })).toBeNull();
  expect(screen.getByText('Failed to load quote details')).toBeInTheDocument();
});

// The same quote, moved from one company to another between two looks at it.
const moved = { ...quote(1), company: 'co-9', company_name: 'Hotel 9' };
const window1 = (open: boolean) => <MemoryRouter><QuoteDetail open={open} quote={quote(1)} onClose={jest.fn()} onQuoteUpdate={jest.fn()} /></MemoryRouter>;

test('a quote opened again shows nothing of the first look when it cannot be loaded', async () => {
  const { rerender } = render(window1(true));
  await act(async () => { answers['q-1'].resolve(quote(1)); });
  expect(screen.getByRole('button', { name: /Send Quote/ })).toBeEnabled();
  rerender(window1(false));
  rerender(window1(true));
  expect(screen.queryByRole('button', { name: /Send Quote/ })).toBeNull();
  await act(async () => { answers['q-1'].reject(new Error('Network Error')); });
  expect(screen.queryByRole('button', { name: /Send Quote/ })).toBeNull();
  expect(screen.getByText('Failed to load quote details')).toBeInTheDocument();
});

test('a quote opened again keeps the newer answer when the older one arrives last', async () => {
  const { rerender } = render(window1(true));
  const older = answers['q-1'];
  rerender(window1(false));
  rerender(window1(true));
  await act(async () => { answers['q-1'].resolve(moved); });
  await act(async () => { older.resolve(quote(1)); });
  fireEvent.click(screen.getByRole('button', { name: /Send Quote/ }));
  expect((await screen.findAllByRole('checkbox', { name: /co-9@example.com/ }))[0]).toBeChecked();
  expect(screen.queryByText(/co-1@example.com/)).toBeNull();
});

test('a quote that could not be loaded says so, offers nothing that needs it, and can be tried again', async () => {
  render(detail(1));
  await act(async () => { answers['q-1'].reject(new Error('Network Error')); });
  expect(screen.queryByText(/Loading/)).toBeNull();
  ['Preview', 'PDF', 'Print'].forEach((name) => expect(screen.queryByRole('button', { name })).toBeNull());
  expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
  fireEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Try again' }));
  await act(async () => { answers['q-1'].resolve(quote(1)); });
  expect(screen.queryByText('Failed to load quote details')).toBeNull();
  expect(screen.getByRole('button', { name: /Send Quote/ })).toBeEnabled();
});

test('a send that finishes for the quote before leaves the send window of this one open', async () => {
  let finish: (value: any) => void = () => {};
  api.sendQuoteEmail.mockReset().mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  const { rerender } = render(detail(1));
  await act(async () => { answers['q-1'].resolve(quote(1)); });
  fireEvent.click(screen.getByRole('button', { name: /Send Quote/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  await waitFor(() => expect(api.sendQuoteEmail).toHaveBeenCalledTimes(1));
  rerender(detail(2));
  await act(async () => { answers['q-2'].resolve(quote(2)); });
  fireEvent.click(screen.getByRole('button', { name: /Send Quote/, hidden: true }));
  await screen.findAllByRole('checkbox', { name: /co-2@example.com/ });
  await act(async () => { finish({ message: 'Quote sent successfully to 1 recipient(s)' }); });
  expect(screen.getAllByRole('checkbox', { name: /co-2@example.com/ })[0]).toBeChecked();
  expect(screen.queryByText(/Quote sent to/)).toBeNull();
});

test.each([
  ['accepted', 'acceptQuote', /Accept/, 'Failed to accept quote', 'Quote accepted successfully'],
  ['rejected', 'rejectQuote', /Reject/, 'Failed to reject quote', 'Quote rejected successfully'],
])('a quote %s late is not reported on the next one', async (_name, call, button, failed, done) => {
  jest.spyOn(window, 'prompt').mockReturnValue('Budget');
  for (const ending of ['resolve', 'reject'] as const) {
    let finish: Record<string, (value?: any) => void> = {};
    api[call].mockReset().mockImplementation(() => new Promise((resolve, reject) => { finish = { resolve, reject }; }));
    const sent = (n: number) => ({ ...quote(n), status: 'Sent' });
    const { rerender, unmount } = render(detail(1));
    await act(async () => { answers['q-1'].resolve(sent(1)); });
    fireEvent.click(screen.getByRole('button', { name: button }));
    await waitFor(() => expect(api[call]).toHaveBeenCalled());
    rerender(detail(2));
    await act(async () => { answers['q-2'].resolve(sent(2)); });
    await act(async () => { finish[ending](new Error('Network Error')); });
    expect(screen.queryByText(failed)).toBeNull();
    expect(screen.queryByText(done)).toBeNull();
    expect(screen.getByText('Q-TEST-2', { selector: 'span' })).toBeInTheDocument();
    unmount();
  }
  (window.prompt as jest.Mock).mockRestore();
});
