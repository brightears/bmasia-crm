// The quote form as the Quotes page opens it, against lists that behave like the API: filtered by company, cut at
// page_size, and arriving in any order. Invented data only.
import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Quotes from './Quotes';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../components/QuoteDetail', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const names = ['getQuotes', 'getQuote', 'getCompaniesSimple', 'getContacts', 'getOpportunities', 'createQuote', 'updateQuote'];
  const calls = Object.fromEntries(names.map((name) => [name, jest.fn()]));
  return {
    __esModule: true,
    default: new Proxy(calls as any, {
      get: (target, key) => (key in target ? target[key] : () => new Promise(() => {})),
    }),
  };
});

const api = ApiService as any;
const companies = [
  { id: 'co-1', name: 'First Test Resort', country: 'Thailand', billing_entity: 'BMAsia (Thailand) Co., Ltd.' },
  { id: 'co-2', name: 'Second Test Resort', country: 'Hong Kong', billing_entity: 'BMAsia Limited' },
];
const listOf = (prefix: string) => {
  const own = (id: string, company: string) => ({ id, company, name: id, title: 'Manager' });
  const all = [
    ...Array.from({ length: 600 }, (_, i) => own(`${prefix}-other-${i}`, 'co-other')),
    own(`${prefix}-stored`, 'co-1'), own(`${prefix}-second`, 'co-1'), own(`${prefix}-elsewhere`, 'co-2'),
  ];
  return async ({ company, page_size = 20 }: any = {}) => {
    const matching = all.filter((record) => !company || record.company === company);
    return { results: matching.slice(0, page_size), count: matching.length };
  };
};
const contacts = listOf('person');
const opportunities = listOf('deal');
const stored: any = {
  id: 'q-1', quote_number: 'Q-TEST-1', company: 'co-1', company_name: 'First Test Resort',
  contact: 'person-stored', contact_name: 'person-stored', opportunity: 'deal-stored', opportunity_name: 'deal-stored',
  quote_type: 'new', status: 'Draft', currency: 'THB', valid_from: '2026-12-01', valid_until: '2026-12-31', notes: 'Old note',
  subtotal: '900.00', tax_amount: '63.00', discount_amount: '0.00', total_value: '963.00',
  line_items: [{
    id: 'line-1', product_service: 'Beat Breeze', description: 'Music service', quantity: '1.00', unit_price: '900.00',
    unit_value: null, discount_percentage: '0.00', tax_rate: '7.00', line_total: '900.00',
  }],
};

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(console, 'warn').mockImplementation(() => {});
  api.getQuotes.mockReset().mockResolvedValue({ results: [], count: 0 });
  api.getQuote.mockReset().mockResolvedValue(stored);
  api.getCompaniesSimple.mockReset().mockResolvedValue(companies);
  api.getContacts.mockReset().mockImplementation(contacts);
  api.getOpportunities.mockReset().mockImplementation(opportunities);
  api.createQuote.mockReset().mockResolvedValue(stored);
  api.updateQuote.mockReset().mockResolvedValue(stored);
});
afterEach(() => jest.restoreAllMocks());

const renderAt = (url: string) => render(<MemoryRouter initialEntries={[url]}><Quotes /></MemoryRouter>);
// By text and label: role queries are slow in a form this large.
const formButton = (name: string) => screen.findByText(name, { selector: 'button' });
const company = () => screen.getAllByLabelText(/^Company/, { selector: 'input[role="combobox"]' }).pop()!;
const openForEditing = async (quote = stored) => {
  api.getQuote.mockResolvedValue(quote);
  renderAt('/quotes?edit=q-1');
  await formButton('Update Quote');
  await waitFor(() => expect(company()).toHaveValue('First Test Resort'));
};
const select = (label: string) => screen.getAllByText(label, { selector: 'label' })
  .map((found) => found.parentElement!.querySelector('[role="combobox"]')).pop()!;
const choose = async (label: string, name: string | RegExp) => {
  fireEvent.mouseDown(select(label));
  fireEvent.click(await screen.findByRole('option', { name }));
  await waitFor(() => expect(screen.queryByRole('listbox')).not.toBeInTheDocument());
};
const chooseCompany = async (name: string) => {
  act(() => company().focus());
  fireEvent.mouseDown(company());
  fireEvent.click(await screen.findByRole('option', { name }));
};
// What the request carries: JSON leaves out undefined, and the API then keeps the stored value.
const saved = async (button = 'Update Quote', call = api.updateQuote) => {
  fireEvent.click(await formButton(button));
  await waitFor(() => expect(call).toHaveBeenCalledTimes(1));
  return JSON.parse(JSON.stringify(call.mock.calls[0][call.mock.calls[0].length - 1]));
};
const storedLinks = { contact: 'person-stored', opportunity: 'deal-stored' };
const links: [string, string, string][] = [['Contact', 'contact', 'person'], ['Opportunity', 'opportunity', 'deal']];

describe('the stored contact and opportunity', () => {
  const orders = ['quote', 'companies', 'contacts', 'opportunities'].reduce<string[][]>(
    (done, name) => done.flatMap((order) =>
      Array.from({ length: order.length + 1 }, (_, i) => [...order.slice(0, i), name, ...order.slice(i)])),
    [[]],
  );

  test.each(orders.map((order) => [order.join(', '), order] as [string, string[]]))(
    'are shown and kept when the data arrives in the order %s', async (_, order) => {
      const arrive: Record<string, () => void> = {};
      const held = (name: string, call: jest.Mock, answer: (params?: any) => Promise<any>) => {
        const arrived = new Promise<void>((resolve) => { arrive[name] = resolve; });
        call.mockImplementation((params: any) => arrived.then(() => answer(params)));
      };
      held('quote', api.getQuote, async () => stored);
      held('companies', api.getCompaniesSimple, async () => companies);
      held('contacts', api.getContacts, contacts);
      held('opportunities', api.getOpportunities, opportunities);
      renderAt('/quotes?edit=q-1');

      let formIsOpen = false;
      for (const name of order) {
        await act(async () => {
          arrive[name]();
          await new Promise((resolve) => setTimeout(resolve, 0));
        });
        if (name === 'quote') {
          formIsOpen = true;
          fireEvent.change(screen.getByLabelText(/internal notes/i), { target: { value: 'Typed early' } });
        }
        if (formIsOpen) {
          expect(select('Contact')).toHaveTextContent('person-stored');
          expect(select('Opportunity')).toHaveTextContent('deal-stored');
          expect(screen.getByLabelText(/internal notes/i)).toHaveValue('Typed early');
        }
      }
      expect(select('Contact')).toHaveTextContent('person-stored - Manager');
      expect(await saved()).toMatchObject({ ...storedLinks, company: 'co-1', notes: 'Typed early' });
    },
  );

  test('are shown and kept when their lists cannot be loaded', async () => {
    api.getContacts.mockRejectedValue(new Error('offline'));
    api.getOpportunities.mockRejectedValue(new Error('offline'));
    await openForEditing();
    expect(await screen.findByText("The company's contacts could not be loaded.")).toBeInTheDocument();
    expect(await screen.findByText("The company's opportunities could not be loaded.")).toBeInTheDocument();
    expect(select('Contact')).toHaveTextContent('person-stored');
    expect(select('Opportunity')).toHaveTextContent('deal-stored');
    expect(await saved()).toMatchObject(storedLinks);
  });

  test.each(links)('%s: every record of the company can be chosen, and no other', async (label, field, prefix) => {
    await openForEditing();
    await choose(label, new RegExp(`^${prefix}-second`));
    fireEvent.mouseDown(select(label));
    expect(screen.getAllByRole('option').map((option) => option.textContent!.replace(' - Manager', '')))
      .toEqual(['None', `${prefix}-stored`, `${prefix}-second`]);
    fireEvent.click(screen.getByRole('option', { name: new RegExp(`^${prefix}-second`) }));
    expect(await saved()).toMatchObject({ ...storedLinks, [field]: `${prefix}-second` });
  });

  test.each(links)('%s: "None" removes it', async (label, field) => {
    await openForEditing();
    await choose(label, 'None');
    expect(await saved()).toMatchObject({ ...storedLinks, [field]: null });
  });
});

describe('another company', () => {
  test('clears both and offers its own records', async () => {
    await openForEditing();
    await chooseCompany('Second Test Resort');
    expect(select('Contact')).not.toHaveTextContent('person-stored');
    expect(select('Opportunity')).not.toHaveTextContent('deal-stored');
    await choose('Contact', /^person-elsewhere/);
    expect(await saved()).toMatchObject({ company: 'co-2', contact: 'person-elsewhere', opportunity: null });
  });

  test('emptying the company clears both', async () => {
    await openForEditing();
    fireEvent.change(company(), { target: { value: '' } });
    await chooseCompany('Second Test Resort');
    expect(await saved()).toMatchObject({ company: 'co-2', contact: null, opportunity: null });
  });

  test('also clears the opportunity that a renewal hides', async () => {
    await openForEditing({ ...stored, quote_type: 'renewal' });
    await chooseCompany('Second Test Resort');
    expect(await saved()).toMatchObject({ company: 'co-2', contact: null, opportunity: null });
  });
});

describe("the quote's own company again", () => {
  const backToOwnCompany = async () => {
    await waitFor(() => expect(company()).toHaveValue('First Test Resort'));
    expect(select('Contact')).toHaveTextContent('person-stored');
    expect(select('Opportunity')).toHaveTextContent('deal-stored');
  };

  test('after another company brings back both stored records', async () => {
    await openForEditing();
    await chooseCompany('Second Test Resort');
    await choose('Contact', /^person-elsewhere/);
    await choose('Opportunity', /^deal-elsewhere/);
    await chooseCompany('First Test Resort');
    await backToOwnCompany();
    expect(await saved()).toMatchObject({ ...storedLinks, company: 'co-1' });
  });

  test('after deleting the company text brings back both stored records', async () => {
    await openForEditing();
    fireEvent.change(company(), { target: { value: '' } });
    await chooseCompany('First Test Resort');
    await backToOwnCompany();
    expect(await saved()).toMatchObject({ ...storedLinks, company: 'co-1' });
  });

  test('after the clear button brings back both stored records', async () => {
    await openForEditing();
    fireEvent.click(screen.getAllByTitle('Clear')[0]);
    await waitFor(() => expect(company()).toHaveValue(''));
    expect(select('Contact')).not.toHaveTextContent('person-stored');
    await chooseCompany('First Test Resort');
    await backToOwnCompany();
    expect(await saved()).toMatchObject({ ...storedLinks, company: 'co-1' });
  });

  test('keeps what the user chose for it before leaving', async () => {
    await openForEditing();
    await choose('Contact', /^person-second/);
    await choose('Opportunity', 'None');
    await chooseCompany('Second Test Resort');
    await chooseCompany('First Test Resort');
    await waitFor(() => expect(select('Contact')).toHaveTextContent('person-second'));
    expect(select('Opportunity')).not.toHaveTextContent('deal-stored');
    expect(await saved()).toMatchObject({ company: 'co-1', contact: 'person-second', opportunity: null });
  });

  test('in a renewal keeps the hidden opportunity', async () => {
    await openForEditing({ ...stored, quote_type: 'renewal' });
    await chooseCompany('Second Test Resort');
    await chooseCompany('First Test Resort');
    await waitFor(() => expect(select('Contact')).toHaveTextContent('person-stored'));
    const payload = await saved();
    expect(payload).toMatchObject({ company: 'co-1', contact: 'person-stored' });
    expect(payload).not.toHaveProperty('opportunity');
  });

  test('in a new quote started from an opportunity does not bring the opportunity back', async () => {
    renderAt('/quotes?new=true&company=co-1&opportunity=deal-second');
    await formButton('Create Quote');
    await waitFor(() => expect(select('Opportunity')).toHaveTextContent('deal-second'));
    await chooseCompany('Second Test Resort');
    await chooseCompany('First Test Resort');
    expect(select('Opportunity')).not.toHaveTextContent('deal-second');
    expect((await saved('Create Quote', api.createQuote)).opportunity ?? null).toBeNull();
  });
});

describe('a renewal, which hides the opportunity', () => {
  test('changing the type to renewal does not remove the stored opportunity', async () => {
    await openForEditing();
    await choose('Quote Type *', 'Renewal');
    const payload = await saved();
    expect(payload.quote_type).toBe('renewal');
    expect(payload).not.toHaveProperty('opportunity');
  });

  test('changing the type back shows the stored opportunity again', async () => {
    await openForEditing();
    await choose('Quote Type *', 'Renewal');
    await choose('Quote Type *', 'New Business');
    expect(select('Opportunity')).toHaveTextContent('deal-stored');
    expect(await saved()).toMatchObject(storedLinks);
  });

  test('a new renewal is created without the opportunity chosen before', async () => {
    renderAt('/quotes?new=true&company=co-1&opportunity=deal-second');
    await formButton('Create Quote');
    await choose('Quote Type *', 'Renewal');
    expect(await saved('Create Quote', api.createQuote)).not.toHaveProperty('opportunity');
  });
});

describe('a new quote', () => {
  test('started from an opportunity keeps it and offers the company\'s contacts', async () => {
    renderAt('/quotes?new=true&company=co-1&opportunity=deal-second');
    await formButton('Create Quote');
    await waitFor(() => expect(select('Opportunity')).toHaveTextContent('deal-second'));
    await choose('Contact', /^person-second/);
    expect(await saved('Create Quote', api.createQuote)).toMatchObject({
      company: 'co-1', contact: 'person-second', opportunity: 'deal-second',
    });
  });

  test('offers to create the opportunity automatically', async () => {
    renderAt('/quotes?new=true&company=co-1&opportunity=deal-second');
    await formButton('Create Quote');
    await choose('Opportunity', 'Auto-create new');
    expect(screen.getByText('Leave empty to auto-create an opportunity')).toBeInTheDocument();
    expect((await saved('Create Quote', api.createQuote)).opportunity ?? null).toBeNull();
  });
});
