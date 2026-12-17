import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import QuoteDetail from './QuoteDetail';
import ApiService from '../services/api';

// Invented data only.
jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const calls: Record<string, any> = { getQuote: jest.fn() };
  return {
    __esModule: true,
    default: new Proxy(calls, {
      get: (target, key) => (key in target ? target[key as string] : () => new Promise(() => {})),
    }),
  };
});

const show = async (discount_amount: string) => {
  const quote: any = {
    id: 'q-1', quote_number: 'HK-QT269932', company: 'co-1', company_name: 'Detail Hotel', status: 'Draft', currency: 'USD',
    valid_from: '2026-12-01', valid_until: '2026-12-31', subtotal: '900.00', tax_amount: '0.00', discount_amount,
    total_value: '900.00', line_items: [], attachments: [], activities: [], created_at: '2026-12-01T00:00:00Z',
  };
  (ApiService as any).getQuote.mockReset().mockResolvedValue(quote);
  render(<MemoryRouter><QuoteDetail open onClose={jest.fn()} quote={quote} onQuoteUpdate={jest.fn()} /></MemoryRouter>);
  await screen.findByText('Subtotal:');
};

test('a quote without a discount on the whole quote shows no discount row', async () => {
  await show('0.00');
  expect(screen.queryByText('Discount:')).not.toBeInTheDocument();
});

test('a discount on the whole quote is shown', async () => {
  await show('100.00');
  expect(screen.getByText('Discount:')).toBeInTheDocument();
  expect(screen.getByText('-USD 100')).toBeInTheDocument();
});
