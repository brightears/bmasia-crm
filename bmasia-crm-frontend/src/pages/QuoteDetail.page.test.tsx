import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import QuoteDetailPage from './QuoteDetail';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/authService', () => ({ __esModule: true, default: { getCurrentUser: () => null, isAuthenticated: () => true } }));
jest.mock('../services/api', () => {
  const calls: Record<string, jest.Mock> = {
    getQuote: jest.fn(),
    convertQuoteToContract: jest.fn(),
    previewQuotePDF: jest.fn(),
    getCompany: jest.fn(),
    sendQuote: jest.fn(),
    sendQuoteEmail: jest.fn(),
    acceptQuote: jest.fn(),
  };
  return {
    __esModule: true,
    default: new Proxy(calls as any, {
      get: (target, key) => (key in target ? target[key] : () => new Promise(() => {})),
    }),
  };
});

const api = ApiService as any;
const quote = {
  id: 'q-1',
  quote_number: 'TH-QT-TEST',
  company: 'co-1',
  company_name: 'Fixture Resort',
  status: 'Accepted',
  currency: 'THB',
  subtotal: 1000,
  discount_amount: 0,
  tax_amount: 0,
  total_value: 1000,
  line_items: [],
  attachments: [],
  activities: [],
  valid_from: '2026-11-01',
  valid_until: '2026-12-01',
  created_at: '2026-11-01T00:00:00Z',
};

let lastLocation: any = null;
const Where: React.FC = () => {
  lastLocation = useLocation();
  return null;
};

const renderAt = (entry: any) =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <Where />
      <Routes>
        <Route path="/quotes/:id" element={<QuoteDetailPage />} />
        <Route path="/contracts" element={<div>contracts page</div>} />
        <Route path="/invoices" element={<div>invoices page</div>} />
        <Route path="/quotes" element={<div>quotes list</div>} />
      </Routes>
    </MemoryRouter>
  );

beforeEach(() => {
  api.getQuote.mockResolvedValue(quote);
  api.convertQuoteToContract.mockResolvedValue({});
  api.previewQuotePDF.mockResolvedValue(new Blob(['%PDF']));
});

it('Convert to Contract opens the contract form pre-filled and writes nothing', async () => {
  const confirm = jest.spyOn(window, 'confirm');
  renderAt('/quotes/q-1');
  fireEvent.click(await screen.findByRole('button', { name: /convert to contract/i }));
  await waitFor(() => expect(lastLocation.pathname).toBe('/contracts'));
  expect(lastLocation.search).toBe('?new=true&company=co-1&quote=q-1');
  expect(api.convertQuoteToContract).not.toHaveBeenCalled();
  expect(confirm).not.toHaveBeenCalled();
  confirm.mockRestore();
});

it('Create Invoice opens the invoice form pre-filled from the quote', async () => {
  renderAt('/quotes/q-1');
  fireEvent.click(await screen.findByRole('button', { name: /create invoice/i }));
  await waitFor(() => expect(lastLocation.pathname).toBe('/invoices'));
  expect(lastLocation.search).toBe('?new=true&company=co-1&quote=q-1');
});

it('Preview opens the PDF preview', async () => {
  const open = jest.spyOn(window, 'open').mockImplementation(() => null);
  (window.URL as any).createObjectURL = jest.fn(() => 'blob:preview');
  renderAt('/quotes/q-1');
  fireEvent.click(await screen.findByRole('button', { name: /^preview$/i }));
  await waitFor(() => expect(open).toHaveBeenCalledWith('blob:preview', '_blank'));
  expect(api.previewQuotePDF).toHaveBeenCalledWith('q-1');
  open.mockRestore();
});

it('the breadcrumb returns to the list view passed along, or the plain list', async () => {
  renderAt({ pathname: '/quotes/q-1', state: { listSearch: 'status=Accepted&page=2' } });
  const crumb = await screen.findByRole('link', { name: 'Quotes' });
  expect(crumb.getAttribute('href')).toBe('/quotes?status=Accepted&page=2');
});

it('Create Invoice is only offered on accepted quotes', async () => {
  api.getQuote.mockResolvedValue({ ...quote, status: 'Sent' });
  renderAt('/quotes/q-1');
  await screen.findByRole('button', { name: /accept/i });
  expect(screen.queryByRole('button', { name: /create invoice/i })).toBeNull();
  expect(screen.getByRole('button', { name: /^preview$/i })).toBeInTheDocument();
});

test('"Send Quote" shows the recipients and text first, and sends only after that', async () => {
  api.getQuote.mockResolvedValue({ ...quote, status: 'Draft' });
  api.getCompany.mockResolvedValue({ contacts: [{ id: 'ct-1', name: 'Test Buyer', email: 'buyer@example.com', receives_quote_emails: true }] });
  api.sendQuoteEmail.mockResolvedValue(undefined);
  renderAt('/quotes/q-1');
  fireEvent.click(await screen.findByRole('button', { name: 'Send Quote' }));
  const send = await screen.findByRole('button', { name: /^Send Email/ });
  expect(api.sendQuoteEmail).not.toHaveBeenCalled();
  fireEvent.click(send);
  await waitFor(() => expect(api.sendQuoteEmail).toHaveBeenCalledTimes(1));
  expect(api.sendQuoteEmail.mock.calls[0][1]).toMatchObject({ recipients: ['buyer@example.com'] });
  expect(api.sendQuote).not.toHaveBeenCalled();
});

test('a quote that arrives late, or cannot be loaded, never puts another customer into the send window', async () => {
  const people: Record<string, any> = { 'co-1': { id: 'c-1', name: 'First', email: 'first@example.com', is_active: true, receives_quote_emails: true },
    'co-2': { id: 'c-2', name: 'Second', email: 'second@example.com', is_active: true, receives_quote_emails: true } };
  const first = { ...quote, status: 'Draft' };
  const second = { ...first, id: 'q-2', quote_number: 'TH-QT-SECOND', company: 'co-2', company_name: 'Second Hotel' };
  const late: Array<(value: any) => void> = [];
  api.getQuote.mockImplementation((id: string) => (id === 'q-1' ? new Promise((resolve) => { late.push(resolve); }) : Promise.resolve(second)));
  api.getCompany.mockImplementation(async (id: string) => ({ contacts: [people[id]] }));
  const Go: React.FC = () => { const navigate = useNavigate(); return <button onClick={() => navigate('/quotes/q-2')}>go on</button>; };
  render(
    <MemoryRouter initialEntries={['/quotes/q-1']}>
      <Go />
      <Routes><Route path="/quotes/:id" element={<QuoteDetailPage />} /></Routes>
    </MemoryRouter>
  );
  await waitFor(() => expect(late.length).toBeGreaterThan(0));
  fireEvent.click(screen.getByText('go on'));
  expect(await screen.findByRole('heading', { name: 'TH-QT-SECOND' })).toBeInTheDocument();
  await act(async () => { late.forEach((answer) => answer(first)); });
  expect(screen.getByRole('heading', { name: 'TH-QT-SECOND' })).toBeInTheDocument();
  expect(screen.queryByText('TH-QT-TEST')).toBeNull();
  fireEvent.click(screen.getAllByRole('button', { name: /^Send/ })[0]);
  expect((await screen.findAllByRole('checkbox', { name: /second@example.com/ }))[0]).toBeChecked();
  expect(screen.queryByText(/first@example.com/)).toBeNull();
});

// One quote page, left and visited again under the same page component. The quote moved to another company meanwhile.
const contactOf = (company: string) => ({ contacts: [{ id: company, name: company, email: `${company}@example.com`, is_active: true, receives_quote_emails: true }] });
const draft = { ...quote, status: 'Draft' };
const movedDraft = { ...draft, company: 'co-9', company_name: 'Ninth Resort' };
const Links: React.FC = () => {
  const navigate = useNavigate();
  return <>{['q-1', 'q-2'].map((id) => <button key={id} onClick={() => navigate(`/quotes/${id}`)}>go to {id}</button>)}</>;
};
const visit = () => {
  const requests: Array<{ id: string; resolve: (value: any) => void; reject: (error: any) => void }> = [];
  api.getQuote.mockReset().mockImplementation((id: string) => new Promise((resolve, reject) => { requests.push({ id, resolve, reject }); }));
  api.getCompany.mockReset().mockImplementation(async (company: string) => contactOf(company));
  render(<MemoryRouter initialEntries={['/quotes/q-1']}><Links /><Routes><Route path="/quotes/:id" element={<QuoteDetailPage />} /></Routes></MemoryRouter>);
  return requests;
};

test('a quote page visited again keeps the newer answer when the older one arrives last', async () => {
  const requests = visit();
  fireEvent.click(screen.getByText('go to q-2'));
  fireEvent.click(screen.getByText('go to q-1'));
  const [older, , newer] = requests;
  await act(async () => { newer.resolve(movedDraft); });
  await act(async () => { older.resolve(draft); });
  fireEvent.click(screen.getAllByRole('button', { name: /^Send/ })[0]);
  expect((await screen.findAllByRole('checkbox', { name: /co-9@example.com/ }))[0]).toBeChecked();
  expect(screen.queryByText(/co-1@example.com/)).toBeNull();
});

test('a quote page visited again shows nothing of the first visit when the quote cannot be loaded', async () => {
  const requests = visit();
  await act(async () => { requests[0].resolve(draft); });
  fireEvent.click(screen.getByText('go to q-2'));
  fireEvent.click(screen.getByText('go to q-1'));
  expect(screen.queryByRole('button', { name: /^Send/ })).toBeNull();
  await act(async () => { requests.forEach((request) => request.reject(new Error('Network Error'))); });
  expect(screen.queryByRole('button', { name: /^Send/ })).toBeNull();
  expect(screen.getByText('Failed to load quote details')).toBeInTheDocument();
});

test('when the quote cannot be loaded again after a send, the page still says who got it', async () => {
  const requests = visit();
  api.sendQuoteEmail.mockReset().mockResolvedValue({ message: 'Quote sent successfully to 1 recipient(s)' });
  await act(async () => { requests.forEach((request) => request.resolve(draft)); });
  fireEvent.click(screen.getAllByRole('button', { name: /^Send/ })[0]);
  fireEvent.click(await screen.findByRole('button', { name: 'Send Email' }));
  await waitFor(() => expect(api.sendQuoteEmail).toHaveBeenCalledTimes(1));
  await act(async () => { requests.forEach((request) => request.reject(new Error('Network Error'))); });
  expect(screen.getByText('Quote sent to co-1@example.com')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^Send/ })).toBeNull();
});

test('a quote page that could not be loaded offers a way back and another try', async () => {
  const requests = visit();
  await act(async () => { requests.forEach((request) => request.reject(new Error('Network Error'))); });
  expect(screen.getByRole('link', { name: 'Back to quotes' })).toHaveAttribute('href', '/quotes');
  const before = requests.length;
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await act(async () => { requests.slice(before).forEach((request) => request.resolve(draft)); });
  expect(screen.queryByText('Failed to load quote details')).toBeNull();
  expect(screen.getAllByRole('button', { name: /^Send/ }).length).toBeGreaterThan(0);
});

test('a quote accepted late is not reported on the page of the next one', async () => {
  let accept: (value?: any) => void = () => {};
  const requests = visit();
  api.acceptQuote.mockReset().mockImplementation(() => new Promise((resolve) => { accept = resolve; }));
  await act(async () => { requests[0].resolve({ ...draft, status: 'Sent' }); });
  fireEvent.click(screen.getAllByRole('button', { name: /Accept/ })[0]);
  await waitFor(() => expect(api.acceptQuote).toHaveBeenCalled());
  fireEvent.click(screen.getByText('go to q-2'));
  await act(async () => { requests.filter((request) => request.id === 'q-2').forEach((request) => request.resolve({ ...draft, id: 'q-2', status: 'Sent' })); });
  await act(async () => { accept(); });
  expect(screen.queryByText('Quote accepted successfully')).toBeNull();
});
