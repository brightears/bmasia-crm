import { Quote } from '../types';
import { formatCalendarDate, parseCalendarDate } from './calendarDate';
import { wholeQuoteDiscount } from './quoteTotals';

const DAY = 24 * 60 * 60 * 1000;

/**
 * A new draft with the same customer, lines, prices and wording as `quote`.
 *
 * It starts today and is valid for as many days as the original. Status dates, attachments and the number
 * are not copied: the server gives every number that starts with "Q-" the next one of the series.
 */
export const copyOfQuote = (quote: Quote, today: Date = new Date()): Partial<Quote> => {
  const from = parseCalendarDate(quote.valid_from);
  const until = parseCalendarDate(quote.valid_until);
  const days = from && until ? Math.max(1, Math.round((until.getTime() - from.getTime()) / DAY)) : 30;
  const validUntil = new Date(today.getFullYear(), today.getMonth(), today.getDate() + days);
  return {
    quote_number: `Q-${Date.now()}`,
    company: quote.company,
    contact: quote.contact || null,
    opportunity: quote.opportunity || null,
    quote_type: quote.quote_type,
    contract_duration_months: quote.contract_duration_months,
    status: 'Draft',
    valid_from: formatCalendarDate(today),
    valid_until: formatCalendarDate(validUntil),
    subtotal: quote.subtotal,
    tax_amount: quote.tax_amount,
    discount_amount: wholeQuoteDiscount(quote).amount,
    total_value: quote.total_value,
    currency: quote.currency,
    billing_entity: quote.billing_entity || '',
    billing_frequency: quote.billing_frequency,
    terms_conditions: quote.terms_conditions || '',
    payment_schedule: quote.payment_schedule || '',
    notes: quote.notes || '',
    line_items: (quote.line_items || []).map((line) => ({
      product_service: line.product_service,
      description: line.description,
      quantity: line.quantity,
      unit_price: line.unit_price,
      unit_value: line.unit_value,
      discount_percentage: line.discount_percentage,
      tax_rate: line.tax_rate,
      line_total: line.line_total,
    })),
  };
};
