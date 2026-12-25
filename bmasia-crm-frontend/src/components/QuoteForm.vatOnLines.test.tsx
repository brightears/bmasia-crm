import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import QuoteForm from './QuoteForm';
import ApiService from '../services/api';

// Invented data only. A stored quote for a client in Thailand whose 7% VAT is stored only on the quote, with 0% on every
// line, opens with 7% on its lines. The server's side is in crm_app/tests/test_quote_website_edit_keeps_data.py.

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const calls: Record<string, any> = { createQuote: jest.fn(), updateQuote: jest.fn() };
  return {
    __esModule: true,
    default: new Proxy(calls, {
      get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})),
    }),
  };
});

const api = ApiService as any;
const companies: any[] = [
  { id: 'th', name: 'Bangkok Hotel', country: 'Thailand', billing_entity: 'BMAsia (Thailand) Co., Ltd.' },
  { id: 'hk', name: 'Harbour Hotel', country: 'Hong Kong', billing_entity: 'BMAsia Limited' },
  { id: 'none', name: 'Nowhere Hotel', country: '', billing_entity: 'BMAsia (Thailand) Co., Ltd.' },
];
const onClose = jest.fn();

// The API returns decimals as strings.
const line = (unit_price: string, fields: Record<string, any> = {}) => {
  const item = { quantity: '1.00', unit_price, discount_percentage: '0.00', ...fields };
  return {
    id: `line-${unit_price}`, product_service: 'Beat Breeze', description: `Music ${unit_price}`, unit_value: null,
    tax_rate: '0.00', ...item,
    line_total: (Number(item.quantity) * Number(item.unit_price) * (1 - Number(item.discount_percentage) / 100)).toFixed(2),
  };
};
const storedQuote = (line_items: any[], subtotal: string, tax_amount: string, fields: Record<string, any> = {}): any => ({
  id: 'q-1', quote_number: 'TH-QT269961', company: 'th', status: 'Draft', currency: 'THB', valid_from: '2026-12-01',
  valid_until: '2026-12-31', notes: 'Old note', subtotal, tax_amount, discount_amount: '0.00',
  total_value: (Number(subtotal) + Number(tax_amount)).toFixed(2), line_items, ...fields,
});
const typical = (fields: Record<string, any> = {}) => storedQuote([line('102300.00')], '102300.00', '7161.00', fields);

const form = (quote: any, props: any = {}) => (
  <QuoteForm open mode="edit" quote={quote} onClose={onClose} onSave={jest.fn()} companies={companies} {...props} />
);

// quantity, unit price, discount %, tax % of every line; the date fields are spinbuttons too
const numberFields = () => screen.getAllByRole('spinbutton').filter(field => field.tagName === 'INPUT') as HTMLInputElement[];
const rates = () => numberFields().filter((_field, index) => index % 4 === 3).map(field => Number(field.value));
const type = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } });
const setPrice = (lineIndex: number, value: string) => type(numberFields()[lineIndex * 4 + 1], value);
const setRate = (lineIndex: number, value: string) => type(numberFields()[lineIndex * 4 + 3], value);
const addLine = () => fireEvent.click(screen.getByRole('button', { name: /add line item/i }));
const removeLine = (description: string) => {
  const row = screen.getByDisplayValue(description).closest('tr') as HTMLElement;
  fireEvent.click(within(row).getAllByRole('button').pop() as HTMLElement);
};
const notice = () => screen.queryByText(/This quote's tax/);
const shownTotals = () => within(screen.getByText('Total:').closest('.MuiPaper-root') as HTMLElement);
const save = async () => {
  fireEvent.click(screen.getByRole('button', { name: /update quote/i }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  return api.updateQuote.mock.calls[0][1];
};

/** The quote as the server stores and returns it after a save. */
const afterSave = (quote: any, payload: any) => ({
  ...quote,
  ...Object.fromEntries(['subtotal', 'tax_amount', 'discount_amount', 'total_value'].map(key => [key, payload[key].toFixed(2)])),
  line_items: payload.line_items.map((item: any) => line(Number(item.unit_price).toFixed(2), {
    ...item, tax_rate: Number(item.tax_rate).toFixed(2),
  })),
});

beforeEach(() => {
  onClose.mockReset();
  api.updateQuote.mockReset().mockResolvedValue({});
});

describe('opening a quote with 7% VAT stored only on the quote', () => {
  test('shows 7% on every line, the stored totals and no notice', () => {
    render(form(storedQuote([line('900.00'), line('0.00', { unit_value: '600.00' })], '900.00', '63.00')));
    expect(rates()).toEqual([7, 7]);
    expect(shownTotals().getByText('THB 63')).toBeInTheDocument();
    expect(shownTotals().getByText('THB 963')).toBeInTheDocument();
    expect(notice()).not.toBeInTheDocument();
  });

  const unchanged: [string, any[], string, string][] = [
    ['one line', [line('102300.00')], '102300.00', '7161.00'],
    ['a line discount and a quantity', [line('1000.00', { quantity: '3.00', discount_percentage: '10.00' })], '2700.00', '189.00'],
    ['lines whose tax rounds to less per line', [line('10.07'), line('10.07'), line('10.07')], '30.21', '2.11'], // 3 x 0.70
    ['lines whose tax rounds to more per line', [line('10.08'), line('10.08'), line('10.08')], '30.24', '2.12'], // 3 x 0.71
    ['half a cent rounded up', [line('10.50')], '10.50', '0.74'],
    ['half a cent rounded down', [line('10.50')], '10.50', '0.73'],
  ];

  test.each(unchanged)('an unchanged save keeps the totals and stores 7%% on the lines: %s', async (_name, lines, subtotal, tax) => {
    const quote = storedQuote(lines, subtotal, tax);
    const { unmount } = render(form(quote));
    const payload = await save();
    const totals = {
      subtotal: Number(subtotal), tax_amount: Number(tax), discount_amount: 0, total_value: Number(quote.total_value),
    };
    expect(payload).toMatchObject(totals);
    expect(payload.line_items.map((item: any) => item.tax_rate)).toEqual(lines.map(() => 7));

    // Opened and saved once more, it stays the same.
    unmount();
    onClose.mockReset();
    api.updateQuote.mockClear();
    render(form(afterSave(quote, payload)));
    expect(rates()).toEqual(lines.map(() => 7));
    expect(await save()).toMatchObject(totals);
  });

  test('a stored copy of the line discounts is no discount on the whole quote', async () => {
    const lines = [line('1000.00', { discount_percentage: '10.00' })];
    render(form(storedQuote(lines, '900.00', '63.00', { discount_amount: '100.00' })));
    expect(rates()).toEqual([7]);
    expect(await save()).toMatchObject({ subtotal: 900, discount_amount: 0, tax_amount: 63, total_value: 963 });
  });

  test('list prices and line discounts are sent back unchanged', async () => {
    const lines = [line('1000.00', { discount_percentage: '10.00' }), line('0.00', { unit_value: '600.00' })];
    render(form(storedQuote(lines, '900.00', '63.00')));
    type(screen.getByLabelText(/internal notes/i), 'New note');
    const payload = await save();
    expect(payload.notes).toBe('New note');
    expect(payload.line_items).toEqual([
      { product_service: 'Beat Breeze', description: 'Music 1000.00', quantity: '1.00', unit_price: '1000.00', unit_value: null,
        discount_percentage: '10.00', tax_rate: 7 },
      { product_service: 'Beat Breeze', description: 'Music 0.00', quantity: '1.00', unit_price: '0.00', unit_value: '600.00',
        discount_percentage: '0.00', tax_rate: 7 },
    ]);
  });
});

describe('changing the quote afterwards', () => {
  test('an added line with 7% gives tax on both', async () => {
    render(form(typical()));
    addLine();
    setPrice(1, '1000');
    expect(rates()).toEqual([7, 7]);
    expect(notice()).not.toBeInTheDocument();
    expect(await save()).toMatchObject({ subtotal: 103300, tax_amount: 7231, total_value: 110531 });
  });

  test('a removed or repriced line changes the tax with it', async () => {
    render(form(storedQuote([line('900.00'), line('100.00')], '1000.00', '70.00')));
    removeLine('Music 100.00');
    expect(shownTotals().getByText('THB 63')).toBeInTheDocument();
    setPrice(0, '500');
    expect(notice()).not.toBeInTheDocument();
    expect(await save()).toMatchObject({ subtotal: 500, tax_amount: 35, total_value: 535 });
  });

  test('a change that is undone gives the stored tax again', async () => {
    render(form(storedQuote([line('10.50')], '10.50', '0.73')));
    setPrice(0, '20');
    setPrice(0, '10.5');
    setRate(0, '10');
    expect(shownTotals().getByText('THB 1.05')).toBeInTheDocument();
    setRate(0, '7');
    addLine();
    fireEvent.click(within(screen.getAllByRole('row').pop() as HTMLElement).getAllByRole('button').pop() as HTMLElement);
    expect(await save()).toMatchObject({ subtotal: 10.5, tax_amount: 0.73, total_value: 11.23 });
  });

  test('also works after the quote was saved with 7% on its lines', async () => {
    const quote = typical();
    const { unmount } = render(form(quote));
    const saved = afterSave(quote, await save());
    unmount();
    onClose.mockReset();
    api.updateQuote.mockClear();
    render(form(saved));
    addLine();
    setPrice(1, '1000');
    expect(await save()).toMatchObject({ subtotal: 103300, tax_amount: 7231, total_value: 110531 });
  });
});

describe('a rate the user sets', () => {
  test('back to 0% stays 0%, drops the tax and shows the notice', async () => {
    const quote = typical();
    const { rerender } = render(form(quote));
    setRate(0, '0');
    expect(notice()).toHaveTextContent("This quote's tax of THB 7,161 is no longer included, because the lines changed.");
    setPrice(0, '102000');
    setPrice(0, '102300');
    type(screen.getByLabelText(/internal notes/i), 'New note');
    rerender(form(quote, { companies: [...companies] }));
    expect(rates()).toEqual([0]);
    const payload = await save();
    expect(payload).toMatchObject({ notes: 'New note', subtotal: 102300, tax_amount: 0, total_value: 102300 });
    expect(payload.line_items[0].tax_rate).toBe(0);
  });

  test('on one line leaves the others at 7%', async () => {
    render(form(storedQuote([line('900.00'), line('100.00')], '1000.00', '70.00')));
    setRate(1, '0');
    expect(rates()).toEqual([7, 0]);
    expect(notice()).toHaveTextContent('tax of THB 70 is replaced by the tax of the lines, THB 63,');
    expect(await save()).toMatchObject({ subtotal: 1000, tax_amount: 63, total_value: 1063 });
  });

  test('is not affected by another company', async () => {
    render(form(typical()));
    fireEvent.mouseDown(screen.getByRole('combobox', { name: /company/i }));
    fireEvent.click(await screen.findByRole('option', { name: 'Harbour Hotel' }));
    expect(rates()).toEqual([7]);
    expect(await save()).toMatchObject({ company: 'hk', tax_amount: 7161, total_value: 109461 });
  });
});

describe('companies that load after the quote', () => {
  const loadLate = (quote: any, change: () => void = () => {}) => {
    const { rerender } = render(form(quote, { companies: [] }));
    expect(rates()[0]).toBe(0);
    change();
    rerender(form(quote));
  };

  test('fill in 7% then', async () => {
    loadLate(typical());
    expect(rates()).toEqual([7]);
    expect(await save()).toMatchObject({ subtotal: 102300, tax_amount: 7161, total_value: 109461 });
  });

  test('keep what was typed', async () => {
    loadLate(typical(), () => {
      type(screen.getByLabelText(/internal notes/i), 'New note');
      type(screen.getByDisplayValue('Music 102300.00'), 'Music for the lobby');
      setPrice(0, '100000');
    });
    const payload = await save();
    expect(payload).toMatchObject({ notes: 'New note', subtotal: 100000, tax_amount: 7000, total_value: 107000 });
    expect(payload.line_items[0]).toMatchObject({ description: 'Music for the lobby', unit_price: 100000, tax_rate: 7 });
  });

  test('fill in nothing once a rate was typed, also when it was set back to 0%', async () => {
    const quote = storedQuote([line('900.00'), line('100.00')], '1000.00', '70.00');
    loadLate(quote, () => { setRate(0, '5'); setRate(0, '0'); });
    expect(rates()).toEqual([0, 0]);
    expect(notice()).not.toBeInTheDocument();
    expect(await save()).toMatchObject({ subtotal: 1000, tax_amount: 70, total_value: 1070 });
  });
});

test('opening the quote again after cancelling fills in 7% again', async () => {
  const quote = typical();
  const { rerender } = render(form(quote));
  setRate(0, '0');
  fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
  await waitFor(() => expect(screen.queryByText('Discard your changes?')).not.toBeInTheDocument());
  rerender(form(quote, { open: false }));
  rerender(form(quote));
  expect(rates()).toEqual([7]);
  expect(notice()).not.toBeInTheDocument();
});

describe('any other quote stays as it is', () => {
  const others: [string, any][] = [
    ['a client outside Thailand', typical({ company: 'hk' })],
    ['a client without a country', typical({ company: 'none' })],
    ['a client that is not in the list', typical({ company: 'unknown' })],
    ['tax one cent above 7%', typical({ tax_amount: '7161.01', total_value: '109461.01' })],
    ['tax one cent below 7%', typical({ tax_amount: '7160.99', total_value: '109460.99' })],
    ['tax at another rate', typical({ tax_amount: '10230.00', total_value: '112530.00' })],
    ['no tax', typical({ tax_amount: '0.00', total_value: '102300.00' })],
    ['a discount on the whole quote', typical({ discount_amount: '1000.00', total_value: '108461.00' })],
    ['a stored subtotal that is not the sum of the lines', storedQuote([line('900.00')], '1000.00', '70.00')],
  ];

  test.each(others)('%s', async (_name, quote) => {
    render(form(quote));
    expect(rates()).toEqual([0]);
    const payload = await save();
    expect(payload.tax_amount).toBe(Number(quote.tax_amount));
    expect(payload.line_items[0].tax_rate).toBe('0.00');
  });

  test('one line already has a rate', () => {
    render(form(storedQuote([line('900.00'), line('100.00', { tax_rate: '7.00' })], '1000.00', '70.00')));
    expect(rates()).toEqual([0, 7]);
  });

  test('still shows the notice when its lines change', () => {
    render(form(typical({ company: 'hk' })));
    setPrice(0, '100000');
    expect(notice()).toHaveTextContent('tax of THB 7,161 is no longer included');
  });
});
