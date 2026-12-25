// The quote or contract form closed while a save was running, and opened for the next record. Invented data only.
import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ContractForm from './ContractForm';
import QuoteForm from './QuoteForm';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const calls: Record<string, any> = { updateQuote: jest.fn(), updateContract: jest.fn(), createQuote: jest.fn(), createContract: jest.fn() };
  return {
    __esModule: true,
    default: new Proxy(calls, { get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})) }),
  };
});

const api = ApiService as any;
const company: any = { id: 'co-1', name: 'Test Resort', billing_entity: 'BMAsia Limited', country: 'Hong Kong' };
const line = { product_service: 'Custom', description: 'Music', quantity: 1, unit_price: 100, discount_percentage: 0, tax_rate: 0, line_total: 100 };
const quote = (n: number): any => ({
  id: `r-${n}`, quote_number: `Q-TEST-${n}`, company: 'co-1', status: 'Draft', valid_from: '2026-11-01', valid_until: '2026-12-01', currency: 'USD',
  subtotal: 100, tax_amount: 0, discount_amount: 0, total_value: 100, line_items: [line], notes: '',
});
const contract = (n: number): any => ({
  id: `r-${n}`, contract_number: `C-TEST-${n}`, company: 'co-1', company_name: 'Test Resort', contract_type: 'Annual', contract_category: 'standard', status: 'Draft',
  start_date: '2026-11-01', end_date: '2027-10-31', value: 100, currency: 'USD', discount_percentage: 0, line_items: [line], service_locations: [], notes: '',
});
const onClose = jest.fn();
const onSave = jest.fn();
const onLateProblem = jest.fn();
const onMaybeSaved = jest.fn();
const common = { mode: 'edit' as const, onClose, onSave, onLateProblem, onMaybeSaved };
const forms: Array<[string, string, string, RegExp, (n: number, open?: boolean) => JSX.Element]> = [
  ['Quote', 'updateQuote', 'Q-TEST-1', /^Update Quote/, (n, open = true) => <QuoteForm {...common} open={open} quote={n === 1 ? one.quote : two.quote} companies={[company]} />],
  ['Contract', 'updateContract', 'C-TEST-1', /^Update Contract/, (n, open = true) => <ContractForm {...common} open={open} contract={n === 1 ? one.contract : two.contract} />],
];
const one = { quote: quote(1), contract: contract(1) };
const two = { quote: quote(2), contract: contract(2) };

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  [onClose, onSave, onLateProblem, onMaybeSaved, api.updateQuote, api.updateContract].forEach((mock) => mock.mockReset());
});
afterEach(() => { jest.useRealTimers(); jest.restoreAllMocks(); });

describe.each(forms)('%s form', (kind, call, number, button, form) => {
  let finish: { resolve: (value: any) => void; reject: (error: any) => void };
  const saveThenOpenTheNext = async () => {
    api[call].mockImplementation(() => new Promise((resolve, reject) => { finish = { resolve, reject }; }));
    const { rerender } = render(form(1));
    fireEvent.click(await screen.findByRole('button', { name: button }));
    await waitFor(() => expect(api[call]).toHaveBeenCalledTimes(1));
    rerender(form(1, false));
    rerender(form(2));
    expect(screen.getByRole('button', { name: button })).toBeEnabled();
    const notes = screen.getAllByLabelText(/^(Internal )?notes/i)[0];
    fireEvent.change(notes, { target: { value: 'typed for the second' } });
    return notes;
  };

  test('a save that finishes late does not close the next form or empty it', async () => {
    const notes = await saveThenOpenTheNext();
    await act(async () => { finish.resolve({ id: 'r-1' }); });
    expect(onSave).toHaveBeenCalledWith({ id: 'r-1' });
    expect(onClose).not.toHaveBeenCalled();
    expect(notes).toHaveValue('typed for the second');
    expect(onLateProblem).not.toHaveBeenCalled();
  });

  test('a save that fails late is told to the page, with its number', async () => {
    const notes = await saveThenOpenTheNext();
    await act(async () => { finish.reject({ response: { status: 400, data: { currency: ['Wrong currency.'] } } }); });
    expect(screen.queryByText(/Wrong currency/)).toBeNull();
    expect(notes).toHaveValue('typed for the second');
    expect(onLateProblem).toHaveBeenCalledWith(expect.stringMatching(new RegExp(`^${kind} ${number} was not saved\\. .*Wrong currency`)));
  });

  test('a save without an answer says that it may have been saved, and the page loads its list on closing', async () => {
    api[call].mockRejectedValue({ code: 'ECONNABORTED', message: 'timeout of 10000ms exceeded' });
    const { rerender } = render(form(1));
    fireEvent.click(await screen.findByRole('button', { name: button }));
    expect(await screen.findByText(new RegExp(`${number} may have been saved.*Check the list`))).toBeInTheDocument();
    expect(screen.queryByText(/timeout of|was not saved|Failed to save/)).toBeNull();
    expect(onMaybeSaved).not.toHaveBeenCalled();
    rerender(form(1, false));
    expect(onMaybeSaved).toHaveBeenCalledTimes(1);
  });

  test('a save without an answer after its form was closed is told the same way', async () => {
    await saveThenOpenTheNext();
    await act(async () => { finish.reject({ response: { status: 504, data: '<html>' } }); });
    expect(onLateProblem).toHaveBeenCalledWith(expect.stringMatching(new RegExp(`${number} may have been saved`)));
    expect(onMaybeSaved).toHaveBeenCalled();
  });

  test('a save that finishes in time closes its form', async () => {
    api[call].mockResolvedValue({ id: 'r-1' });
    render(form(1));
    fireEvent.click(await screen.findByRole('button', { name: button }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });
});

test('a source quote that arrives late does not fill the contract that is open by now', async () => {
  let arrive: (value: any) => void = () => {};
  const names = ['getCompaniesSimple', 'getQuotes', 'getQuote'];
  api.getCompaniesSimple = jest.fn().mockResolvedValue([company]);
  api.getQuotes = jest.fn().mockResolvedValue({ results: [] });
  api.getQuote = jest.fn().mockImplementation(() => new Promise((resolve) => { arrive = resolve; }));
  // The form asks for the quote half a second after its company is filled in. That is test time here: on the real clock
  // it was half of what `waitFor` allows, and a slow machine used up the rest.
  jest.useFakeTimers();
  const { rerender } = render(<ContractForm open mode="create" contract={null} initialCompanyId="co-1" initialQuoteId="q-9" onClose={onClose} onSave={onSave} />);
  await waitFor(() => expect(api.getQuote).toHaveBeenCalledWith('q-9'));
  rerender(<ContractForm open={false} mode="create" contract={null} onClose={onClose} onSave={onSave} />);
  rerender(<ContractForm open mode="edit" contract={two.contract} onClose={onClose} onSave={onSave} />);
  await act(async () => { arrive({ ...quote(9), line_items: [{ ...line, description: 'Music of the late quote' }] }); });
  expect(screen.queryByDisplayValue('Music of the late quote')).toBeNull();
  expect(screen.getAllByDisplayValue('Music').length).toBeGreaterThan(0);
  names.forEach((name) => delete api[name]);
});
