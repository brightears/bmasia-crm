import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ContractDetail from './ContractDetail';
import ApiService from '../services/api';

jest.mock('./timeline/CompanyTimeline', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({
  __esModule: true,
  default: { getContract: jest.fn(), getInvoices: jest.fn(), getEmailLogs: jest.fn(), getContractZones: jest.fn(), getContractDocuments: jest.fn(), updateContract: jest.fn() },
}));

// Invented data.
const api = ApiService as any;
const contract = {
  id: 'c-1', company: 'co-1', company_name: 'Test Resort', contract_number: 'TH-CT-TEST', contract_type: 'Annual', status: 'Sent', start_date: '2026-01-01', end_date: '2026-12-31',
  value: '108000.00', monthly_value: 9000, currency: 'THB', payment_terms: '', billing_frequency: 'Annual', discount_percentage: '0.00', outstanding_amount: 0, days_until_expiry: 6,
  is_expiring_soon: false, renewal_notice_sent: false, auto_renew: false, service_locations: [], created_at: '2026-01-01', updated_at: '2026-01-01',
};
const email = (id: string) => ({ id, to_email: `${id}@example.com`, from_email: 'office@example.com', status: 'sent', status_display: 'Sent', email_type_display: 'Contract Sent', created_at: '2026-01-02T03:00:00Z' });
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset().mockResolvedValue([]));
  api.getContract.mockResolvedValue(contract);
  api.getInvoices.mockResolvedValue({ results: [{ id: 'i-1', invoice_number: 'TH-IV-TEST', total_amount: '115560.00', currency: 'THB', status: 'Paid', issue_date: '2026-01-05', due_date: '2026-02-04' }] });
  api.getEmailLogs.mockResolvedValue(['a', 'b', 'c', 'd'].map(email));
});
const show = () => render(<MemoryRouter><ContractDetail contractId="c-1" onEdit={jest.fn()} /></MemoryRouter>);

test('invoices open, missing payment terms are not invented, and further emails are counted', async () => {
  show();
  expect(await screen.findByText('THB 108,000')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'TH-IV-TEST' })).toHaveAttribute('href', '/invoices?open=i-1');
  expect(screen.queryByText('Net 30')).toBeNull();
  expect(screen.queryByText(/d@example.com/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Show All 4' }));
  expect(screen.getByText(/d@example.com/)).toBeInTheDocument();
  expect(screen.getAllByText('From office@example.com')).toHaveLength(4);
  expect(await screen.findByText(/No documents yet/)).toBeInTheDocument();
});

test('a status change that fails says so', async () => {
  api.updateContract.mockRejectedValue({ response: { status: 400, data: { error: 'The contract has no signed document.' } } });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Mark as Signed' }));
  expect(api.updateContract).not.toHaveBeenCalled(); // the signing date is asked first
  fireEvent.click(screen.getByRole('button', { name: 'Mark as signed' }));
  expect(await screen.findByText('The contract has no signed document.')).toBeInTheDocument();
});

test.each([
  [0, 'This contract ends today. The renewal notice is not marked as sent.'],
  [1, 'This contract ends in 1 day. The renewal notice is not marked as sent.'],
  [59, 'This contract ends in 59 days. The renewal notice is not marked as sent.'],
])('a contract with %i days left says so in a sentence', async (days, sentence) => {
  api.getContract.mockResolvedValue({ ...contract, status: 'Active', is_expiring_soon: true, days_until_expiry: days });
  show();
  expect(await screen.findByText(sentence)).toBeInTheDocument();
});
