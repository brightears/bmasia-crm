import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import QuoteForm from './QuoteForm';
import ApiService from '../services/api';

// Invented data only. The same cases and figures are in crm_app/tests/test_quote_line_discounts.py,
// which checks that the server stores the total shown here.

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
const company: any = { id: 'co-1', name: 'Line Discount Hotel', billing_entity: 'BMAsia Limited', country: 'Hong Kong' };

type Line = [quantity: string, unitPrice: string, discount: string, tax: string];

// The API returns decimals as strings.
const lineItem = ([quantity, unit_price, discount_percentage, tax_rate]: Line, index: number) => ({
  id: `line-${index}`,
  product_service: 'Beat Breeze',
  description: `Line ${index}`,
  quantity,
  unit_price,
  discount_percentage,
  tax_rate,
  line_total: (Number(quantity) * Number(unit_price) * (1 - Number(discount_percentage) / 100)).toFixed(2),
});

const storedQuote = (lines: Line[], stored: Record<string, string>): any => ({
  id: 'q-1',
  quote_number: 'HK-QT269921',
  company: 'co-1',
  status: 'Draft',
  currency: 'USD',
  valid_from: '2026-12-01',
  valid_until: '2026-12-31',
  line_items: lines.map(lineItem),
  ...stored,
});

const renderForm = (props: any) => render(
  <QuoteForm open onClose={jest.fn()} onSave={jest.fn()} companies={[company]} contacts={[]} opportunities={[]}
    {...props} />,
);

const shownTotal = () => within(screen.getByText('Total:').closest('.MuiPaper-root') as HTMLElement);

const save = async (button: RegExp, call: jest.Mock) => {
  fireEvent.click(await screen.findByRole('button', { name: button }));
  await waitFor(() => expect(call).toHaveBeenCalled());
  return call.mock.calls[0][call === api.updateQuote ? 1 : 0];
};

const editAndSave = (quote: any) => {
  renderForm({ mode: 'edit', quote });
  return save(/update quote/i, api.updateQuote);
};

beforeEach(() => {
  api.createQuote.mockReset().mockResolvedValue({});
  api.updateQuote.mockReset().mockResolvedValue({});
});

const cases: [string, Line[], Record<string, number>, string][] = [
  ['one line', [['1.00', '1000.00', '10.00', '0.00']],
    { subtotal: 900, tax_amount: 0, total_value: 900 }, '100.00'],
  ['one line with VAT', [['1.00', '1000.00', '10.00', '7.00']],
    { subtotal: 900, tax_amount: 63, total_value: 963 }, '100.00'],
  ['several lines', [['2.00', '500.00', '10.00', '7.00'], ['1.00', '300.00', '0.00', '7.00'], ['3.00', '99.99', '5.00', '0.00']],
    { subtotal: 1484.97, tax_amount: 84, total_value: 1568.97 }, '115.00'],
  ['half cents', [['1.00', '10.30', '25.00', '0.00'], ['1.00', '10.10', '25.00', '0.00'], ['1.00', '0.30', '25.00', '0.00']],
    { subtotal: 15.54, tax_amount: 0, total_value: 15.54 }, '5.18'],
];

test.each(cases)('editing sends line discounts in the subtotal only: %s', async (_name, lines, expected) => {
  const payload = await editAndSave(storedQuote(lines, {
    subtotal: '0.00', tax_amount: expected.tax_amount.toFixed(2), discount_amount: '0.00', total_value: '0.00',
  }));
  expect(payload).toMatchObject({ ...expected, discount_amount: 0 });
});

test.each(cases)('a stored copy of the line discounts is not sent back: %s', async (_name, lines, expected, copied) => {
  const payload = await editAndSave(storedQuote(lines, {
    subtotal: expected.subtotal.toFixed(2), tax_amount: expected.tax_amount.toFixed(2),
    discount_amount: copied, total_value: expected.total_value.toFixed(2),
  }));
  expect(payload).toMatchObject({ ...expected, discount_amount: 0 });
});

test('a new quote sends the line discount in the subtotal only, and the total it shows', async () => {
  renderForm({ mode: 'create', quote: { company: 'co-1' } });
  const [quantity, unitPrice, discount, tax] = screen.getAllByRole('spinbutton')
    .filter(field => field.tagName === 'INPUT'); // the date fields are spinbuttons too
  fireEvent.change(quantity, { target: { value: '1' } });
  fireEvent.change(unitPrice, { target: { value: '1000' } });
  fireEvent.change(discount, { target: { value: '10' } });
  fireEvent.change(tax, { target: { value: '7' } });

  expect(shownTotal().getByText('USD 963')).toBeInTheDocument();
  const payload = await save(/create quote/i, api.createQuote);
  expect(payload).toMatchObject({ subtotal: 900, discount_amount: 0, tax_amount: 63, total_value: 963 });
});

test('a discount on the whole quote is kept and counted in the total', async () => {
  const quote = storedQuote([['1.00', '1000.00', '10.00', '7.00']], {
    subtotal: '900.00', tax_amount: '63.00', discount_amount: '50.00', total_value: '913.00',
  });
  renderForm({ mode: 'edit', quote });

  expect(shownTotal().getByText('-USD 50')).toBeInTheDocument();
  expect(shownTotal().getByText('USD 913')).toBeInTheDocument();
  const payload = await save(/update quote/i, api.updateQuote);
  expect(payload).toMatchObject({ subtotal: 900, discount_amount: 50, tax_amount: 63, total_value: 913 });
});

test('a whole-quote discount equal to the line discounts is kept when the stored total subtracts it', async () => {
  const payload = await editAndSave(storedQuote([['1.00', '1000.00', '10.00', '7.00']], {
    subtotal: '900.00', tax_amount: '63.00', discount_amount: '100.00', total_value: '863.00',
  }));
  expect(payload).toMatchObject({ subtotal: 900, discount_amount: 100, tax_amount: 63, total_value: 863 });
});

test('tax stored on the amount after the whole-quote discount stays that way', async () => {
  const payload = await editAndSave(storedQuote([['1.00', '1000.00', '0.00', '7.00']], {
    subtotal: '1000.00', tax_amount: '63.00', discount_amount: '100.00', total_value: '963.00',
  }));
  expect(payload).toMatchObject({ subtotal: 1000, discount_amount: 100, tax_amount: 63, total_value: 963 });
});

test('a new quote does not take over the discount of the quote edited before it', async () => {
  const props = { onClose: jest.fn(), onSave: jest.fn(), companies: [company], contacts: [], opportunities: [] };
  const quote = storedQuote([['1.00', '1000.00', '0.00', '0.00']], {
    subtotal: '1000.00', tax_amount: '0.00', discount_amount: '100.00', total_value: '900.00',
  });
  const { rerender } = render(<QuoteForm open mode="edit" quote={quote} {...props} />);
  rerender(<QuoteForm open mode="create" quote={{ company: 'co-1' } as any} {...props} />);

  const payload = await save(/create quote/i, api.createQuote);
  expect(payload.discount_amount).toBe(0);
});
