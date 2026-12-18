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

const taxAfter = (discount: number, sums: { subtotal: number; tax: number }): number =>
  sums.subtotal ? sums.tax * ((sums.subtotal - discount) / sums.subtotal) : sums.tax;

const AMOUNTS: (keyof Line)[] = ['quantity', 'unit_price', 'discount_percentage', 'tax_rate'];

/**
 * The stored tax of a quote while `lines` still have the amounts and tax rates it was stored with.
 *
 * Tax can be stored on the quote alone, with 0% on its lines, so it cannot be recalculated from them.
 * Once an amount or rate changes this is undefined, and the tax follows the line tax rates.
 */
export const storedTax = (quote: Pick<Quote, 'tax_amount' | 'line_items'>, lines: Line[]): number | undefined => {
  const stored = quote.line_items || [];
  const unchanged = stored.length === lines.length
    && lines.every((line, index) => AMOUNTS.every(field => Number(line[field]) === Number(stored[index][field])));
  return unchanged ? Number(quote.tax_amount) || 0 : undefined;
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

/** The tax stored only on the quote, its lines giving none, when `taxAmount` no longer includes it; otherwise 0. */
export const droppedTax = (quote: Pick<Quote, 'tax_amount' | 'line_items'>, taxAmount: number): number =>
  (taxAmount === 0 && sumLines(quote.line_items || []).tax === 0 ? Number(quote.tax_amount) || 0 : 0);

/**
 * The discount on the whole quote that a stored quote carries.
 *
 * Quotes saved by an older version of the form hold a copy of their line discounts in `discount_amount`,
 * while the stored total does not subtract it. That copy is not a discount on the whole quote.
 * The server applies the same test (crm_app/services/quote_discounts.py).
 */
export const wholeQuoteDiscount = (
  quote: Pick<Quote, 'discount_amount' | 'tax_amount' | 'total_value' | 'line_items'>,
): WholeQuoteDiscount => {
  const amount = Number(quote.discount_amount) || 0;
  if (!amount) return NO_DISCOUNT;

  const sums = sumLines(quote.line_items || []);
  const tax = Number(quote.tax_amount) || 0;
  const total = Number(quote.total_value) || 0;
  const undiscounted = sums.subtotal + tax;
  const copiesLineDiscounts = sums.lineDiscounts > 0 && Math.abs(amount - sums.lineDiscounts) < 0.011;
  if (copiesLineDiscounts && Math.abs(total - undiscounted) < Math.abs(total - (undiscounted - amount))) {
    return NO_DISCOUNT;
  }
  return { amount, reducesTax: Math.abs(tax - taxAfter(amount, sums)) < Math.abs(tax - sums.tax) };
};
