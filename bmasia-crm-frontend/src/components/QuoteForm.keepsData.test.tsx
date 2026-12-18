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

test('an unrelated edit does not add tax to a quote stored without it', async () => {
  editForm(storedQuote([line({ tax_rate: '7.00' })]));
  expect(await saveEdit()).toMatchObject({ tax_amount: 0, total_value: 900 });
});

describe('notice that the stored tax is dropped', () => {
  const NOTICE = /no longer included/;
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
    expect(numberFields().map((field: any) => Number(field.value))).toEqual([1, 50, 0, 7]);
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
    expect(numberFields().map((field: any) => Number(field.value))).toEqual([1, 50, 0, 7]);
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
