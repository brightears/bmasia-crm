import { copyOfQuote } from './duplicateQuote';

const quote: any = {
  id: 'q-1', quote_number: 'Q-TEST-1', company: 'co-1', contact: 'ct-1', opportunity: null, status: 'Accepted',
  quote_type: 'renewal', contract_duration_months: 24, valid_from: '2026-01-31', valid_until: '2026-03-02',
  subtotal: 900, tax_amount: 63, discount_amount: 0, total_value: 963, currency: 'THB', billing_entity: 'Entity',
  billing_frequency: 'Quarterly', terms_conditions: 'Terms', payment_schedule: 'Two parts', notes: 'Note',
  accepted_date: '2026-02-01', attachments: [{ id: 'a-1' }],
  line_items: [{ id: 'l-1', quote: 'q-1', product_service: 'Music', description: 'Lobby', quantity: 1, unit_price: 1000,
    unit_value: 1200, discount_percentage: 10, tax_rate: 7, line_total: 900 }],
};

test('a copy is a new draft with the same customer, lines and wording', () => {
  const copy: any = copyOfQuote(quote, new Date(2026, 11, 24, 23, 30));
  expect(copy).toMatchObject({
    company: 'co-1', contact: 'ct-1', opportunity: null, status: 'Draft', quote_type: 'renewal',
    contract_duration_months: 24, tax_amount: 63, total_value: 963, currency: 'THB', billing_entity: 'Entity',
    billing_frequency: 'Quarterly', terms_conditions: 'Terms', payment_schedule: 'Two parts', notes: 'Note',
  });
  expect(copy.line_items).toEqual([{ product_service: 'Music', description: 'Lobby', quantity: 1, unit_price: 1000,
    unit_value: 1200, discount_percentage: 10, tax_rate: 7, line_total: 900 }]);
  ['id', 'accepted_date', 'attachments'].forEach(field => expect(copy).not.toHaveProperty(field));
  expect(copy.quote_number).not.toBe(quote.quote_number);
});

test('a copy starts today and stays valid as long as the original', () => {
  expect(copyOfQuote(quote, new Date(2026, 11, 24, 23, 30)))
    .toMatchObject({ valid_from: '2026-12-24', valid_until: '2027-01-23' });
});

test('an old copy of the line discounts is not taken off a second time', () => {
  expect(copyOfQuote({ ...quote, discount_amount: 100 }).discount_amount).toBe(0);
});
