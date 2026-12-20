import { Quote, QuoteLineItem } from '../types';

/**
 * Totals of a quote as the server stores them.
 *
 * Line discounts are already taken off the subtotal. `discount_amount` is a separate discount on the
 * whole quote: total = subtotal - discount_amount + tax.
 */
type Line = Pick<QuoteLineItem, 'quantity' | 'unit_price' | 'discount_percentage' | 'tax_rate'>;

export interface WholeQuoteDiscount {
  amount: number;
  /** Tax was stored on the amount after this discount, so it is recalculated that way. */
  reducesTax: boolean;
}

export const NO_DISCOUNT: WholeQuoteDiscount = { amount: 0, reducesTax: false };

// toFixed(6) first removes floating-point noise (772.4999999999999), so half cents round up as in the database.
const toCents = (value: number): number => Math.round(Number((value * 100).toFixed(6))) / 100;

const sumLines = (lines: Line[]) => lines.reduce(
  (sums, line) => {
    const gross = line.quantity * line.unit_price;
    const lineDiscount = gross * (line.discount_percentage / 100);
    const net = toCents(gross - lineDiscount); // the server stores each line in whole cents
    return {
      subtotal: sums.subtotal + net,
      lineDiscounts: sums.lineDiscounts + lineDiscount,
      tax: sums.tax + net * (line.tax_rate / 100),
    };
  },
  { subtotal: 0, lineDiscounts: 0, tax: 0 },
);

type Sums = ReturnType<typeof sumLines>;

const taxAfter = (discount: number, sums: Sums): number =>
  sums.subtotal ? sums.tax * ((sums.subtotal - discount) / sums.subtotal) : sums.tax;

const equalsLineDiscounts = (amount: number, sums: Sums): boolean =>
  sums.lineDiscounts > 0 && Math.abs(amount - sums.lineDiscounts) < 0.011;

type StoredTotals = Pick<Quote, 'discount_amount' | 'tax_amount' | 'total_value' | 'line_items'>;

/**
 * The tax a stored quote carries.
 *
 * Some quotes have tax rates on their lines and a total that includes that tax, but 0 as tax amount.
 * Their tax is read from the total, so that the total stays as stored. A total without tax gives 0.
 */
const taxOf = (quote: StoredTotals): number => {
  const tax = Number(quote.tax_amount) || 0;
  const lines = quote.line_items || [];
  const sums = sumLines(lines);
  if (tax || !sums.tax) return tax;

  const amount = Number(quote.discount_amount) || 0;
  const total = Number(quote.total_value) || 0;
  // A copy of the line discounts is not subtracted from the total (see wholeQuoteDiscount).
  const discounts = equalsLineDiscounts(amount, sums) ? [amount, 0] : [amount];
  const taxInTotal = (discount: number) => toCents(total - (sums.subtotal - discount));
  if (discounts.some(discount => taxInTotal(discount) === 0)) return 0;

  const rounding = 0.01 * lines.length + 0.001; // tax may have been rounded per line
  const isLineTax = (value: number, discount: number) =>
    [sums.tax, taxAfter(discount, sums)].some(expected => Math.abs(value - expected) <= rounding);
  const match = discounts.find(discount => isLineTax(taxInTotal(discount), discount));
  return match === undefined ? 0 : taxInTotal(match);
};

export const THAI_VAT_RATE = 7;

/**
 * Whether a stored quote has Thai VAT on the quote alone: its tax is 7% of the subtotal, every line has 0%,
 * and no discount on the whole quote blurs what the tax was calculated on.
 */
export const hasThaiVatOnlyOnQuote = (quote: StoredTotals & Pick<Quote, 'subtotal'>): boolean => {
  const lines = quote.line_items || [];
  const tax = Number(quote.tax_amount) || 0;
  const subtotal = Number(quote.subtotal) || 0;
  return tax > 0
    && lines.every(line => Number(line.tax_rate) === 0)
    && toCents(sumLines(lines).subtotal) === subtotal
    && Math.abs(tax - subtotal * (THAI_VAT_RATE / 100)) < 0.00501 // half a cent may have been rounded either way
    && wholeQuoteDiscount(quote).amount === 0;
};

const AMOUNTS: (keyof Line)[] = ['quantity', 'unit_price', 'discount_percentage', 'tax_rate'];

/**
 * The stored tax of a quote while `lines` still have the amounts and tax rates it was stored with.
 *
 * Tax can be stored on the quote alone, with 0% on its lines, so it cannot be recalculated from them.
 * Once an amount or rate changes this is undefined, and the tax follows the line tax rates.
 */
export const storedTax = (quote: StoredTotals, lines: Line[]): number | undefined => {
  const stored = quote.line_items || [];
  const unchanged = stored.length === lines.length
    && lines.every((line, index) => AMOUNTS.every(field => Number(line[field]) === Number(stored[index][field])));
  return unchanged ? taxOf(quote) : undefined;
};

export const calculateQuoteTotals = (
  lines: Line[], discount: WholeQuoteDiscount = NO_DISCOUNT, keptTax?: number,
) => {
  const sums = sumLines(lines);
  const subtotal = toCents(sums.subtotal);
  const taxAmount = keptTax ?? toCents(discount.reducesTax ? taxAfter(discount.amount, sums) : sums.tax);
  return {
    subtotal,
    lineDiscounts: toCents(sums.lineDiscounts),
    discountAmount: discount.amount,
    taxAmount,
    total: toCents(subtotal - discount.amount + taxAmount),
  };
};

/**
 * The tax stored only on the quote, its lines giving none, when `taxAmount` is too low to replace it; otherwise 0.
 *
 * Too low means less than the stored tax in proportion to the new subtotal. A cent of rounding is allowed for.
 */
export const droppedTax = (
  quote: Pick<Quote, 'tax_amount' | 'line_items'>, { subtotal, taxAmount }: { subtotal: number; taxAmount: number },
): number => {
  const stored = Number(quote.tax_amount) || 0;
  const sums = sumLines(quote.line_items || []);
  if (!stored || sums.tax) return 0;
  const growth = sums.subtotal ? subtotal / sums.subtotal : 1;
  return taxAmount < (stored - 0.01) * growth - 0.01 ? stored : 0;
};

/**
 * The discount on the whole quote that a stored quote carries.
 *
 * Quotes saved by an older version of the form hold a copy of their line discounts in `discount_amount`,
 * while the stored total does not subtract it. That copy is not a discount on the whole quote.
 * The server applies the same test (crm_app/services/quote_discounts.py).
 */
export const wholeQuoteDiscount = (quote: StoredTotals): WholeQuoteDiscount => {
  const amount = Number(quote.discount_amount) || 0;
  if (!amount) return NO_DISCOUNT;

  const sums = sumLines(quote.line_items || []);
  const tax = taxOf(quote);
  const total = Number(quote.total_value) || 0;
  const undiscounted = sums.subtotal + tax;
  if (equalsLineDiscounts(amount, sums) && Math.abs(total - undiscounted) < Math.abs(total - (undiscounted - amount))) {
    return NO_DISCOUNT;
  }
  return { amount, reducesTax: Math.abs(tax - taxAfter(amount, sums)) < Math.abs(tax - sums.tax) };
};
