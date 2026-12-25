import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import InvoiceForm from './InvoiceForm';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => ({
  __esModule: true,
  default: { updateInvoice: jest.fn(), getNextInvoiceNumber: jest.fn(), getContracts: jest.fn() },
}));

// Invented data. The Thai invoice deliberately has a 0% line, which must survive a corrected company choice.
const api = ApiService as any;
const companies: any[] = [
  { id: 'co-1', name: 'Own Test Resort', billing_entity: 'BMAsia (Thailand) Co., Ltd.', country: 'Thailand' },
  { id: 'co-2', name: 'Other Test Hotel', billing_entity: 'BMAsia Limited', country: 'Hong Kong' },
];
const invoice: any = {
  id: 'inv-1', invoice_number: 'INV-TEST-1', company: 'co-1', contract: 'ct-1', contract_number: 'CT-1', status: 'Draft',
  issue_date: '2026-11-01', due_date: '2026-12-01', discount_amount: 0, currency: 'THB', billing_entity: '',
  payment_terms: 'Net 30',
  line_items: [{ description: 'Lobby', product_service: 'Music service', quantity: 1, unit_price: 100, tax_rate: 0, total: 100 }],
};

beforeEach(() => {
  api.updateInvoice.mockReset().mockResolvedValue({ id: 'inv-1' });
  api.getContracts.mockReset().mockImplementation(({ company }: any) => Promise.resolve({
    results: company === 'co-1' ? [{ id: 'ct-1', company: 'co-1', contract_number: 'CT-1', currency: 'THB', value: 100 }] : [],
  }));
});

const chooseCompany = async (name: string) => {
  const input = screen.getByRole('combobox', { name: /^Company/ });
  fireEvent.change(input, { target: { value: name } });
  fireEvent.click(await screen.findByRole('option', { name: new RegExp(name) }));
};
const save = async () => {
  fireEvent.click(screen.getByRole('button', { name: 'Update Invoice' }));
  await waitFor(() => expect(api.updateInvoice).toHaveBeenCalledTimes(1));
  return api.updateInvoice.mock.calls[0][1];
};
const show = () => render(
  <InvoiceForm open mode="edit" invoice={invoice} companies={companies} onClose={jest.fn()} onSave={jest.fn()} />);

test('choosing another company and then the right one again keeps the contract and VAT rates', async () => {
  show();
  await chooseCompany('Other Test Hotel');
  await chooseCompany('Own Test Resort');
  const saved = await save();
  expect(saved.contract).toBe('ct-1');
  expect(Number(saved.line_items[0].tax_rate)).toBe(0);
});

test('another company does not take the contract with it', async () => {
  show();
  await chooseCompany('Other Test Hotel');
  const saved = await save();
  expect(saved).toMatchObject({ company: 'co-2', contract: null });
});
