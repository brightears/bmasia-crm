import React from 'react';
import { render, screen, within } from '@testing-library/react';
import WinBack from './WinBack';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({ __esModule: true, default: { getWinBackSummary: jest.fn(), getWinBackCandidates: jest.fn() } }));

// Invented data. The style rules decide which copy is seen at which width; jsdom does not apply them,
// so this only checks that everything a narrow screen hides is also said under the customer's name.
const candidate = {
  id: 'w-1', company_name: 'Test Resort', company_industry: 'Hotels', company_country: 'Thailand', contract_number: '', product: 'beatbreeze', product_display: 'Beat Breeze',
  churned_on: '2026-09-26', annual_value: '48000.00', currency: 'THB', zones: 4, contact_name: 'Anna Archer', contact_email: 'anna@example.com', status: 'replied',
  status_display: 'Replied', churn_reason: 'price', churn_reason_display: 'Price', churn_reason_detail: 'Found a cheaper service',
};

test('value, zones, contact and the reason for leaving are also in the first cell', async () => {
  (ApiService as any).getWinBackSummary.mockResolvedValue({ drafter: 'session' });
  (ApiService as any).getWinBackCandidates.mockResolvedValue({ results: [candidate, { ...candidate, id: 'w-2', company_name: 'Other Resort', contact_email: '', zones: 1 }] });
  render(<WinBack />);
  const cell = within((await screen.findByText('Test Resort')).closest('td')!);
  expect(cell.getByText('THB 48,000, 4 zones')).toBeInTheDocument();
  expect(cell.getByText('Anna Archer, anna@example.com')).toBeInTheDocument();
  expect(cell.getByText('Why they left: Price. Found a cheaper service')).toBeInTheDocument();
  expect(within(screen.getByText('Other Resort').closest('td')!).getByText('No emailable contact')).toBeInTheDocument();
});
