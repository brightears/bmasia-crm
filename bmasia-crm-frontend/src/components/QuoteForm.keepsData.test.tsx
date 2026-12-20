import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import QuoteForm from './QuoteForm';
import ApiService from '../services/api';

// Invented data only. The form must send back what it does not show or what the user did not change.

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
const props = {
  onClose: jest.fn(),
  onSave: jest.fn(),
  companies: [{ id: 'co-1', name: 'Keeps Data Hotel', billing_entity: 'BMAsia Limited', country: 'Hong Kong' }] as any[],
  contacts: [],
  opportunities: [],
};

// The API returns decimals as strings.
const line = (fields: Record<string, any> = {}) => ({
  id: 'line-1', product_service: 'Beat Breeze', description: 'Music service', quantity: '1.00', unit_price: '900.00',
  unit_value: null, discount_percentage: '0.00', tax_rate: '0.00', line_total: '900.00', ...fields,
});
const freeLine = line({
  id: 'line-2', product_service: 'Soundtrack Player', description: 'Player', unit_price: '0.00', unit_value: '600.00',
  line_total: '0.00',
});

const storedQuote = (line_items: any[], fields: Record<string, any> = {}): any => ({
  id: 'q-1', quote_number: 'HK-QT269931', company: 'co-1', status: 'Draft', currency: 'THB',
  valid_from: '2026-12-01', valid_until: '2026-12-31', notes: 'Old note', terms_conditions: 'Old terms',
  subtotal: '900.00', tax_amount: '0.00', discount_amount: '0.00', total_value: '900.00', line_items, ...fields,
});

const taxOnQuoteOnly = (fields: Record<string, any> = {}) =>
  storedQuote([line()], { tax_amount: '63.00', total_value: '963.00', ...fields });

const editForm = (quote: any) => render(<QuoteForm open mode="edit" quote={quote} {...props} />);
// quantity, unit price, discount %, tax % of every line; the date fields are spinbuttons too
const numberFields = () => screen.getAllByRole('spinbutton').filter(field => field.tagName === 'INPUT');
const type = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } });
const shownTotals = () => within(screen.getByText('Total:').closest('.MuiPaper-root') as HTMLElement);

const clickSave = () => fireEvent.click(screen.getByRole('button', { name: /update quote|create quote/i }));
const saveEdit = async () => {
  clickSave();
  await waitFor(() => expect(props.onClose).toHaveBeenCalled());
  return api.updateQuote.mock.calls[0][1];
};

beforeEach(() => {
  props.onClose.mockReset();
  props.onSave.mockReset();
  api.createQuote.mockReset().mockResolvedValue({});
  api.updateQuote.mockReset().mockResolvedValue({});
});

describe('list price of complimentary items', () => {
  test('is sent back unchanged, and a line without one stays without', async () => {
    editForm(storedQuote([line(), freeLine]));
    type(screen.getByLabelText(/internal notes/i), 'New note');
    const payload = await saveEdit();
    expect(payload.notes).toBe('New note');
    expect(payload.line_items.map((item: any) => item.unit_value)).toEqual([null, '600.00']);
  });

  test('stays with its line when another line is removed', async () => {
    editForm(storedQuote([line(), freeLine]));
    const firstRow = screen.getByDisplayValue('Music service').closest('tr') as HTMLElement;
    fireEvent.click(within(firstRow).getAllByRole('button').pop() as HTMLElement);
    const payload = await saveEdit();
    expect(payload.line_items).toEqual([expect.objectContaining({ description: 'Player', unit_value: '600.00' })]);
  });

  test.each([['Beat Breeze', 'Beat Breeze'], ['Custom (Manual Entry)', '']])('is not carried over to another product: %s', async (option, product_service) => {
    editForm(storedQuote([line(), freeLine]));
    const row = screen.getByDisplayValue('Player').closest('tr') as HTMLElement;
    fireEvent.mouseDown(within(row).getByRole('combobox'));
    fireEvent.click(await screen.findByRole('option', { name: option }));
    const payload = await saveEdit();
    expect(payload.line_items[1]).toMatchObject({ product_service, unit_value: null });
  });
});

describe('tax stored only on the quote', () => {
  test('is shown and kept when something else is edited', async () => {
    editForm(taxOnQuoteOnly());
    expect(shownTotals().getByText('THB 63')).toBeInTheDocument();
    expect(shownTotals().getByText('THB 963')).toBeInTheDocument();
    type(screen.getByLabelText(/internal notes/i), 'New note');
    expect(await saveEdit()).toMatchObject({ subtotal: 900, tax_amount: 63, total_value: 963 });
  });

  test('is kept when only the wording of a line changes', async () => {
    editForm(taxOnQuoteOnly());
    type(screen.getByDisplayValue('Music service'), 'Music service for the lobby');
    expect(await saveEdit()).toMatchObject({ tax_amount: 63, total_value: 963 });
  });

  test('is kept next to a discount on the whole quote', async () => {
    editForm(taxOnQuoteOnly({ discount_amount: '100.00', total_value: '863.00' }));
    expect(await saveEdit()).toMatchObject({ discount_amount: 100, tax_amount: 63, total_value: 863 });
  });

  test('is kept when a number is changed and changed back', async () => {
    editForm(taxOnQuoteOnly());
    type(numberFields()[1], '1000');
    type(numberFields()[1], '900');
    expect(await saveEdit()).toMatchObject({ tax_amount: 63, total_value: 963 });
  });

  test('follows the line tax rates once the amounts of the lines change', async () => {
    editForm(taxOnQuoteOnly());
    type(numberFields()[1], '1000');
    type(numberFields()[3], '7');
    expect(await saveEdit()).toMatchObject({ subtotal: 1000, tax_amount: 70, total_value: 1070 });
  });
});

// Lines with 7% tax and no tax amount on the quote: the stored total tells whether the tax is in it.
describe('tax of the lines that is missing from the stored tax amount', () => {
  type Numbers = [quantity: string, unitPrice: string, discount: string];
  const taxed = (lines: Numbers[], discount_amount: string, total_value: string) => storedQuote(
    lines.map(([quantity, unit_price, discount_percentage], index) => line({
      id: `line-${index}`, description: `Line ${index}`, quantity, unit_price, discount_percentage, tax_rate: '7.00',
    })),
    { tax_amount: '0.00', discount_amount, total_value },
  );
  const halfCents: Numbers[] = [['1.00', '10.30', '25.00'], ['1.00', '10.10', '25.00'], ['1.00', '0.30', '25.00']];

  const inTheTotal: [string, Numbers[], string, string, Record<string, number>][] = [
    ['one line', [['1.00', '10500.00', '0.00']], '0.00', '11235.00', { tax_amount: 735, discount_amount: 0 }],
    ['a line discount', [['1.00', '1000.00', '10.00']], '0.00', '963.00', { tax_amount: 63, discount_amount: 0 }],
    ['a whole-quote discount, tax on the full amount', [['1.00', '1000.00', '0.00']], '100.00', '970.00',
      { tax_amount: 70, discount_amount: 100 }],
    ['a whole-quote discount, tax on the reduced amount', [['1.00', '1000.00', '0.00']], '100.00', '963.00',
      { tax_amount: 63, discount_amount: 100 }],
    ['a whole-quote discount equal to the line discounts', [['1.00', '1000.00', '10.00']], '100.00', '863.00',
      { tax_amount: 63, discount_amount: 100 }],
    ['a stored copy of the line discounts', [['1.00', '1000.00', '10.00']], '100.00', '963.00',
      { tax_amount: 63, discount_amount: 0 }],
    ['half cents', halfCents, '0.00', '16.63', { tax_amount: 1.09, discount_amount: 0 }],
    ['half cents rounded the other way', halfCents, '0.00', '16.62', { tax_amount: 1.08, discount_amount: 0 }],
  ];

  test.each(inTheTotal)('is shown and saved when the stored total includes it: %s', async (_name, lines, discount, total, expected) => {
    editForm(taxed(lines, discount, total));
    expect(screen.queryByText(/This quote's tax/)).not.toBeInTheDocument();
    expect(await saveEdit()).toMatchObject({ ...expected, total_value: Number(total) });
  });

  const notInTheTotal: [string, Numbers[], string, string, number][] = [
    ['one line', [['1.00', '900.00', '0.00']], '0.00', '900.00', 0],
    ['a line discount', [['1.00', '1000.00', '10.00']], '0.00', '900.00', 0],
    ['a whole-quote discount', [['1.00', '1000.00', '0.00']], '100.00', '900.00', 100],
    ['a stored copy of the line discounts', [['1.00', '1000.00', '10.00']], '100.00', '900.00', 0],
    ['half cents', halfCents, '0.00', '15.54', 0],
    ['a stored copy of line discounts that is as large as the tax', [['1.00', '100.00', '6.54']], '6.54', '93.46', 0],
  ];

  test.each(notInTheTotal)('is not added when the stored total has no tax: %s', async (_name, lines, discount, total, kept) => {
    editForm(taxed(lines, discount, total));
    expect(await saveEdit()).toMatchObject({ tax_amount: 0, discount_amount: kept, total_value: Number(total) });
  });

  test('is not guessed from a total that fits neither', async () => {
    editForm(taxed([['1.00', '900.00', '0.00']], '0.00', '940.00'));
    expect(await saveEdit()).toMatchObject({ tax_amount: 0, total_value: 900 });
  });

  test.each([
    ['on the full amount', '970.00', { tax_amount: 140, total_value: 2040 }],
    ['on the reduced amount', '963.00', { tax_amount: 133, total_value: 2033 }],
  ])('keeps its basis next to a whole-quote discount when an amount changes: %s', async (_name, total, expected) => {
    editForm(taxed([['1.00', '1000.00', '0.00']], '100.00', total));
    type(numberFields()[1], '2000');
    expect(await saveEdit()).toMatchObject({ discount_amount: 100, ...expected });
  });
});

describe('notice that the stored tax is dropped or replaced', () => {
  const NOTICE = /This quote's tax/;
  const notice = () => screen.queryByText(NOTICE);
  const changePrice = (value = '1000') => type(numberFields()[1], value);

  test('names the amount and what to do, before saving', () => {
    editForm(taxOnQuoteOnly({ tax_amount: '7161.00', total_value: '8061.00' }));
    expect(notice()).not.toBeInTheDocument();
    changePrice();
    expect(notice()).toHaveTextContent(
      "This quote's tax of THB 7,161 is no longer included, because the lines changed. Set the Tax % on the lines to add tax.",
    );
  });

  test('appears when a line is added', () => {
    editForm(taxOnQuoteOnly());
    fireEvent.click(screen.getByRole('button', { name: /add line item/i }));
    expect(notice()).toBeInTheDocument();
  });

  test('appears when a line is removed', () => {
    editForm(taxOnQuoteOnly({ line_items: [line(), freeLine] }));
    const row = screen.getByDisplayValue('Player').closest('tr') as HTMLElement;
    fireEvent.click(within(row).getAllByRole('button').pop() as HTMLElement);
    expect(notice()).toBeInTheDocument();
  });

  test('goes away when the change is undone', () => {
    editForm(taxOnQuoteOnly());
    changePrice();
    expect(notice()).toBeInTheDocument();
    changePrice('900');
    expect(notice()).not.toBeInTheDocument();
    expect(shownTotals().getByText('THB 63')).toBeInTheDocument();
  });

  test('goes away when the lines give tax again', () => {
    editForm(taxOnQuoteOnly());
    changePrice();
    type(numberFields()[3], '7');
    expect(notice()).not.toBeInTheDocument();
    type(numberFields()[3], '0');
    expect(notice()).toBeInTheDocument();
  });

  test('stays when a taxed line is added, and names the smaller tax', () => {
    editForm(taxOnQuoteOnly({ tax_amount: '7161.00', line_items: [line({ unit_price: '102300.00' })] }));
    fireEvent.click(screen.getByRole('button', { name: /add line item/i }));
    type(numberFields()[5], '1000');
    type(numberFields()[7], '7');
    expect(notice()).toHaveTextContent(
      "This quote's tax of THB 7,161 is replaced by the tax of the lines, THB 70, because the lines changed. "
      + 'Check the Tax % on every line.',
    );
    type(numberFields()[3], '7');
    expect(shownTotals().getByText('THB 7,231')).toBeInTheDocument();
    expect(notice()).not.toBeInTheDocument();
  });

  test('stays when the new tax is above the stored tax but too low for the lines', () => {
    editForm(taxOnQuoteOnly());
    fireEvent.click(screen.getByRole('button', { name: /add line item/i }));
    type(numberFields()[5], '2000');
    type(numberFields()[7], '7');
    expect(notice()).toHaveTextContent('tax of THB 63 is replaced by the tax of the lines, THB 140,');
  });

  test('is not shown when a smaller amount has the same tax rate', () => {
    editForm(taxOnQuoteOnly());
    type(numberFields()[3], '7');
    changePrice('500');
    expect(shownTotals().getByText('THB 35')).toBeInTheDocument();
    expect(notice()).not.toBeInTheDocument();
  });

  test('is not shown for a cent of rounding', () => {
    editForm(taxOnQuoteOnly({ line_items: [line({ unit_price: '10.07' })], tax_amount: '0.71' })); // 7% is 0.7049
    type(numberFields()[3], '7');
    expect(notice()).not.toBeInTheDocument();
    changePrice('10070');
    expect(notice()).not.toBeInTheDocument();
  });

  test('names the amount in the currency it was stored in', () => {
    editForm(taxOnQuoteOnly({ currency: 'USD' }));
    changePrice();
    expect(notice()).toHaveTextContent('tax of USD 63 is');
  });

  test('is not shown when only the wording changes', () => {
    editForm(taxOnQuoteOnly());
    type(screen.getByDisplayValue('Music service'), 'Music service for the lobby');
    expect(notice()).not.toBeInTheDocument();
  });

  test('is not shown for a quote stored without tax', () => {
    editForm(storedQuote([line()]));
    changePrice();
    expect(notice()).not.toBeInTheDocument();
  });

  test('is not shown for tax that comes from the lines, even when its rate is set to 0', () => {
    editForm(taxOnQuoteOnly({ line_items: [line({ tax_rate: '7.00' })] }));
    changePrice();
    expect(notice()).not.toBeInTheDocument();
    type(numberFields()[3], '0');
    expect(notice()).not.toBeInTheDocument();
  });

  test('is not shown on a new quote', () => {
    render(<QuoteForm open mode="create" quote={{ company: 'co-1' } as any} {...props} />);
    changePrice();
    type(numberFields()[3], '0');
    expect(notice()).not.toBeInTheDocument();
  });

  test('does not block saving or change what is sent', async () => {
    editForm(taxOnQuoteOnly());
    changePrice();
    expect(notice()).toBeInTheDocument();
    expect(shownTotals().getAllByText('THB 1,000')).toHaveLength(2); // subtotal and total
    const payload = await saveEdit();
    expect(payload).toMatchObject({ subtotal: 1000, discount_amount: 0, tax_amount: 0, total_value: 1000 });
    expect(payload.line_items).toEqual([{
      product_service: 'Beat Breeze', description: 'Music service', quantity: '1.00', unit_price: 1000, unit_value: null,
      discount_percentage: '0.00', tax_rate: '0.00',
    }]);
  });
});

describe('a new quote after a saved one', () => {
  const createAfterSaving = async (first: React.ReactElement) => {
    const { rerender } = render(first);
    clickSave();
    await waitFor(() => expect(props.onClose).toHaveBeenCalled());
    rerender(React.cloneElement(first, { open: false }));
    rerender(<QuoteForm open mode="create" quote={null} {...props} />);
  };

  test('starts empty after an edit', async () => {
    await createAfterSaving(
      <QuoteForm open mode="edit" quote={storedQuote([line(), freeLine], { status: 'Sent', payment_schedule: 'Two parts' })}
        {...props} />,
    );
    expect(screen.queryByDisplayValue('Music service')).not.toBeInTheDocument();
    expect(numberFields().map((field: any) => Number(field.value))).toEqual([1, 50, 0, 0]);
    expect(screen.getByLabelText(/internal notes/i)).toHaveValue('');
    expect(screen.getByLabelText(/payment schedule/i)).toHaveValue('');
    expect(screen.queryByDisplayValue('Old terms')).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /company/i })).toHaveValue('');
  });

  test('starts empty after a new quote', async () => {
    const { rerender } = render(<QuoteForm open mode="create" quote={{ company: 'co-1' } as any} {...props} />);
    type(screen.getByLabelText(/internal notes/i), 'First quote');
    type(numberFields()[1], '1234');
    clickSave();
    await waitFor(() => expect(props.onClose).toHaveBeenCalled());
    rerender(<QuoteForm open={false} mode="create" quote={null} {...props} />);
    rerender(<QuoteForm open mode="create" quote={null} {...props} />);
    expect(screen.getByLabelText(/internal notes/i)).toHaveValue('');
    expect(numberFields().map((field: any) => Number(field.value))).toEqual([1, 50, 0, 0]);
  });

  test('a failed save keeps what was typed', async () => {
    api.updateQuote.mockRejectedValue({ response: { data: {} } });
    editForm(taxOnQuoteOnly());
    type(screen.getByLabelText(/internal notes/i), 'New note');
    clickSave();
    expect(await screen.findByText('Failed to save quote')).toBeInTheDocument();
    expect(screen.getByLabelText(/internal notes/i)).toHaveValue('New note');
    expect(screen.getByDisplayValue('Music service')).toBeInTheDocument();
    expect(props.onClose).not.toHaveBeenCalled();
  });
});
