import React from 'react';
import { act, render, screen } from '@testing-library/react';
import ContractForm from './ContractForm';
import ApiService from '../services/api';
import { Contract } from '../types';

jest.mock('../services/api', () => ({
  __esModule: true,
  default: {
    getCompaniesSimple: jest.fn(), getMasterAgreements: jest.fn(), getContractTemplates: jest.fn(),
    getQuotes: jest.fn(), getQuote: jest.fn(), updateContract: jest.fn(), createContract: jest.fn(),
    uploadContractDocument: jest.fn(),
  },
}));

const thaiCompany = { id: 'co-th', name: 'Thai Test Hotel', country: 'Thailand', billing_entity: 'BMAsia (Thailand) Co., Ltd.' };

const quote = {
  id: 'q-1', company: 'co-th', quote_number: 'Q-TEST-1', status: 'Accepted', currency: 'USD', total_value: 1000,
  line_items: [
    { product_service: 'Soundtrack Your Brand', description: '', quantity: 1, unit_price: 1000, discount_percentage: 0, tax_rate: '7.00' },
    { product_service: 'Soundtrack Player', description: '', quantity: 1, unit_price: 500, discount_percentage: 0, tax_rate: '0.00' },
  ],
};

const thaiContract = {
  id: 'contract-th', company: 'co-th', company_name: 'Thai Test Hotel', contract_number: 'TEST-TH-1',
  contract_type: 'Annual', status: 'Active', start_date: '2026-01-01', end_date: '2026-12-31', value: 5000,
  discount_percentage: 0, tax_rate: 7, currency: 'THB', service_locations: [], contract_zones: [],
  line_items: [{ id: 'li-1', product_service: 'Windows Mini PC', description: 'Windows Mini PC', quantity: 1,
    unit_price: 5000, discount_percentage: 0, tax_rate: 7, line_total: 5000 }],
  created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
} as unknown as Contract;

// The company list answers after this many milliseconds
const companiesAfter = (ms: number) => {
  (ApiService.getCompaniesSimple as jest.Mock).mockImplementation(
    () => new Promise(resolve => setTimeout(() => resolve([thaiCompany]), ms)));
};

// Lets timers and requests run in small steps, so React applies each answer as it arrives
const wait = async (ms: number) => {
  for (let waited = 0; waited < ms; waited += 100) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 100)); });
  }
};

const currency = () =>
  (screen.getByText('Currency', { selector: 'label' }).parentElement!.querySelector('input') as HTMLInputElement).value;
const taxRates = () =>
  screen.getAllByRole('spinbutton').filter(el => el.getAttribute('max') === '100').map(el => (el as HTMLInputElement).value);

beforeEach(() => {
  jest.clearAllMocks();
  (ApiService.getMasterAgreements as jest.Mock).mockResolvedValue([]);
  (ApiService.getContractTemplates as jest.Mock).mockResolvedValue({ results: [] });
  (ApiService.getQuotes as jest.Mock).mockResolvedValue({ results: [quote] });
  (ApiService.getQuote as jest.Mock).mockResolvedValue(quote);
});

test.each([0, 1500])(
  'a contract started from a quote keeps the quote currency and tax rates when companies answer after %i ms',
  async ms => {
    companiesAfter(ms);
    render(<ContractForm open mode="create" contract={null} onClose={jest.fn()} onSave={jest.fn()}
      initialCompanyId="co-th" initialQuoteId="q-1" />);
    await wait(ms + 1200);
    expect(currency()).toBe('USD');
    expect(taxRates()).toEqual(['7', '0']);
  },
  15000,
);

test('editing a Thai contract shows its Thailand-only product when companies answer late', async () => {
  companiesAfter(300);
  render(<ContractForm open mode="edit" contract={thaiContract} onClose={jest.fn()} onSave={jest.fn()} />);
  await wait(600);
  expect(screen.getAllByText('Windows Mini PC', { selector: '[role="combobox"], [role="button"]' })).toHaveLength(1);
});
