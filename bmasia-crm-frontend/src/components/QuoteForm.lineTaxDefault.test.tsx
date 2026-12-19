import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import QuoteForm from './QuoteForm';
import ApiService from '../services/api';

// Invented data only. In a new quote the Tax % of a line follows the company's country until the user sets it.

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
const companies: any[] = [
  { id: 'th', name: 'Bangkok Hotel', country: 'Thailand', billing_entity: 'BMAsia (Thailand) Co., Ltd.' },
  { id: 'hk', name: 'Harbour Hotel', country: 'Hong Kong', billing_entity: 'BMAsia Limited' },
];
const form = (props: any = {}) => (
  <QuoteForm open mode="create" quote={null} onClose={jest.fn()} onSave={jest.fn()} companies={companies} contacts={[]}
    opportunities={[]} {...props} />
);
const preset = (company: string) => ({ company } as any);

// quantity, unit price, discount %, tax % of every line; the date fields are spinbuttons too
const numberFields = () => screen.getAllByRole('spinbutton').filter(field => field.tagName === 'INPUT') as HTMLInputElement[];
const rates = () => numberFields().filter((_field, index) => index % 4 === 3).map(field => Number(field.value));
const setRate = (lineIndex: number, value: string) =>
  fireEvent.change(numberFields()[lineIndex * 4 + 3], { target: { value } });
const addLine = () => fireEvent.click(screen.getByRole('button', { name: /add line item/i }));
const pickCompany = async (name: string) => {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: /company/i }));
  fireEvent.click(await screen.findByRole('option', { name }));
};

beforeEach(() => {
  api.createQuote.mockReset().mockResolvedValue({});
  api.updateQuote.mockReset().mockResolvedValue({});
});

test('is 0 before a company is picked, then follows the company', async () => {
  render(form());
  expect(rates()).toEqual([0]);
  await pickCompany('Bangkok Hotel');
  expect(rates()).toEqual([7]);
  await pickCompany('Harbour Hotel');
  expect(rates()).toEqual([0]);
});

test('is 0 again when the company is cleared', async () => {
  render(form());
  await pickCompany('Bangkok Hotel');
  fireEvent.change(screen.getByRole('combobox', { name: /company/i }), { target: { value: '' } });
  expect(rates()).toEqual([0]);
});

test.each([['th', 7], ['hk', 0]])('follows a preset company: %s', (company, rate) => {
  render(form({ quote: preset(company) }));
  expect(rates()).toEqual([rate]);
});

test.each([['th', 7], ['hk', 0]])('follows a preset company when the companies load late: %s', (company, rate) => {
  const quote = preset(company);
  const { rerender } = render(form({ quote, companies: [] }));
  rerender(form({ quote }));
  expect(rates()).toEqual([rate]);
});

test('is sent and counted in the total', async () => {
  render(form({ quote: preset('th') }));
  fireEvent.click(screen.getByRole('button', { name: /create quote/i }));
  await waitFor(() => expect(api.createQuote).toHaveBeenCalled());
  const payload = api.createQuote.mock.calls[0][0];
  expect(payload).toMatchObject({ subtotal: 50, tax_amount: 3.5, total_value: 53.5 });
  expect(payload.line_items).toEqual([{
    product_service: 'Soundtrack Your Brand', description: expect.any(String), quantity: 1, unit_price: 50,
    discount_percentage: 0, tax_rate: 7,
  }]);
});

test('a rate the user has set is never changed', async () => {
  render(form());
  setRate(0, '5');
  await pickCompany('Bangkok Hotel');
  expect(rates()).toEqual([5]);
  setRate(0, '0');
  await pickCompany('Harbour Hotel');
  await pickCompany('Bangkok Hotel');
  expect(rates()).toEqual([0]);
});

test('a rate the user has set survives companies that load late', () => {
  const quote = preset('th');
  const { rerender } = render(form({ quote, companies: [] }));
  setRate(0, '3');
  rerender(form({ quote }));
  expect(rates()).toEqual([3]);
});

test('added lines of a new quote follow the company too, each until its rate is set', async () => {
  render(form());
  addLine();
  addLine();
  setRate(2, '10');
  expect(rates()).toEqual([0, 0, 10]);
  await pickCompany('Bangkok Hotel');
  expect(rates()).toEqual([7, 7, 10]);
});

test('other changes to a line keep its rate following the company', async () => {
  render(form());
  fireEvent.change(numberFields()[1], { target: { value: '80' } });
  await pickCompany('Bangkok Hotel');
  expect(rates()).toEqual([7]);
});

describe('a stored quote', () => {
  const stored: any = {
    id: 'q-1', quote_number: 'TH-QT269951', company: 'hk', status: 'Draft', currency: 'THB', valid_from: '2026-12-01',
    valid_until: '2026-12-31', subtotal: '900.00', tax_amount: '45.00', discount_amount: '0.00', total_value: '945.00',
    line_items: [{ id: 'l-1', product_service: 'Beat Breeze', description: 'Music', quantity: '1.00', unit_price: '900.00',
      discount_percentage: '0.00', tax_rate: '5.00', line_total: '900.00' }],
  };

  test('keeps its rates when the company changes or loads late', async () => {
    const { rerender } = render(form({ mode: 'edit', quote: stored, companies: [] }));
    rerender(form({ mode: 'edit', quote: stored }));
    expect(rates()).toEqual([5]);
    await pickCompany('Bangkok Hotel');
    expect(rates()).toEqual([5]);
  });

  test('gives an added line the rate of the country when it is added', async () => {
    render(form({ mode: 'edit', quote: { ...stored, company: 'th' } }));
    addLine();
    expect(rates()).toEqual([5, 7]);
    await pickCompany('Harbour Hotel');
    expect(rates()).toEqual([5, 7]);
  });
});
