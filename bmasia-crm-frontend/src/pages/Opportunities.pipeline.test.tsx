import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import Opportunities from './Opportunities';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const getOpportunities = jest.fn();
  const getUsers = () => Promise.resolve({ results: [], count: 0 });
  return {
    __esModule: true,
    default: new Proxy({ getOpportunities, getUsers } as any, {
      get: (target, key) => (key in target ? target[key] : () => new Promise(() => {})),
    }),
  };
});

let mockRole = 'Admin';
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u-1', role: mockRole } }) }));

const getOpportunities = (ApiService as any).getOpportunities as jest.Mock;

const opp = (i: number, stage = 'Contacted', value = '1000.00') => ({
  id: `o-${i}`,
  name: `Fixture deal ${i}`,
  company: 'co-1',
  company_name: 'Fixture Resort',
  stage,
  expected_value: value,
  weighted_value: '100.00',
  probability: 10,
  service_type: 'soundtrack',
  is_active: true,
  created_at: '2026-11-01T00:00:00Z',
});

let lastLocation: any = null;
const Where: React.FC = () => {
  lastLocation = useLocation();
  return null;
};

const renderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <Where />
      <Routes>
        <Route path="/opportunities" element={<Opportunities />} />
        <Route path="/opportunities/:id" element={<div>opportunity page</div>} />
      </Routes>
    </MemoryRouter>
  );

beforeEach(() => {
  mockRole = 'Admin';
  getOpportunities.mockReset();
  getOpportunities.mockImplementation((params: any) =>
    Promise.resolve(
      params.page_size === 1000
        ? { results: Array.from({ length: 30 }, (_, i) => opp(i)), count: 30 }
        : { results: [opp(1), opp(2)], count: 30 }
    )
  );
});

it('the pipeline loads its own list (up to 1000) with the same filters, so totals cover more than the table page', async () => {
  renderAt('/opportunities?q=fixture&stage=Contacted&page=2');
  await waitFor(() => expect(getOpportunities).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole('tab', { name: /pipeline/i }));
  await waitFor(() => expect(getOpportunities).toHaveBeenCalledTimes(2));
  expect(getOpportunities).toHaveBeenLastCalledWith({
    page: 1,
    page_size: 1000,
    ordering: '-created_at',
    company__billing_entity: 'BMAsia Limited',
    search: 'fixture',
    stage: 'Contacted',
  });
  // 30 deals of 1,000 each, not the table page's 2
  expect(await screen.findByText('USD 30,000')).toBeInTheDocument();
  expect(screen.queryByText(/the board shows the first/i)).toBeNull();
});

it('says so on the board when the server has more than the limit', async () => {
  getOpportunities.mockImplementation((params: any) =>
    Promise.resolve(
      params.page_size === 1000
        ? { results: Array.from({ length: 3 }, (_, i) => opp(i)), count: 1200 }
        : { results: [opp(1)], count: 1200 }
    )
  );
  renderAt('/opportunities');
  await waitFor(() => expect(getOpportunities).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole('tab', { name: /pipeline/i }));
  expect(await screen.findByText(/the board shows the first 3 of 1,200 matching opportunities/i)).toBeInTheDocument();
});

it('opening an opportunity passes the list view along for the breadcrumb', async () => {
  renderAt('/opportunities?stage=Contacted&page=2');
  fireEvent.click(await screen.findByText('Fixture deal 1'));
  await waitFor(() => expect(lastLocation.pathname).toBe('/opportunities/o-1'));
  expect(lastLocation.state).toEqual({ listSearch: 'stage=Contacted&page=2' });
});

it('the board leaves won and lost deals out of its total and keeps currencies apart', async () => {
  getOpportunities.mockResolvedValue({
    results: [
      { ...opp(1), effective_currency: 'USD' },
      { ...opp(2), effective_currency: 'THB', expected_value: '5000.00' },
      { ...opp(3, 'Won'), effective_currency: 'USD', expected_value: '700.00' },
      { ...opp(4, 'Lost'), effective_currency: 'USD', expected_value: '900.00' },
    ],
    count: 4,
  });
  renderAt('/opportunities');
  fireEvent.click(await screen.findByRole('tab', { name: /pipeline/i }));
  await screen.findByText('Fixture deal 4');
  const text = document.body.textContent ?? '';
  expect(text).toContain('USD 1,000');
  expect(text).toContain('THB 5,000');
  expect(text).not.toMatch(/6,000|6,700|7,600|2,600/);
});

it('a role without edit rights is offered no way to add or change a deal', async () => {
  mockRole = 'Owner';
  renderAt('/opportunities');
  await screen.findByText('Fixture deal 1');
  expect(screen.queryByRole('button', { name: /new opportunity|add opportunity/i })).toBeNull();
  fireEvent.click(screen.getAllByTestId('MoreVertIcon')[0].closest('button') as HTMLElement);
  expect(await screen.findByRole('menuitem', { name: /view/i })).toBeInTheDocument();
  expect(screen.queryByRole('menuitem', { name: /edit|delete/i })).toBeNull();
});

const separateKinds = [
  { ...opp(1), effective_currency: 'USD', deal_kind: 'renewal', expected_value: '4000.00' },
  { ...opp(2), effective_currency: 'USD', deal_kind: 'prospecting', expected_value: '300.00' },
];

it('with only renewals and prospecting leads left, the summary has no open new business', async () => {
  getOpportunities.mockResolvedValue({ results: separateKinds, count: 2 });
  renderAt('/opportunities');
  fireEvent.click(await screen.findByRole('tab', { name: /pipeline/i }));
  const summary = (await screen.findByText('Pipeline Summary')).closest('.MuiPaper-root') as HTMLElement;
  expect(summary).toHaveTextContent('2 open renewals and prospecting leads are on the board but not in these totals.');
  expect(summary).toHaveTextContent('0Open Opportunities');
  expect(summary).not.toHaveTextContent(/4,300|4,000|300/);
});

it('with the kind filter on renewals, the summary is about renewals and says so', async () => {
  getOpportunities.mockResolvedValue({ results: separateKinds.slice(0, 1), count: 1 });
  renderAt('/opportunities?kind=renewal');
  fireEvent.click(await screen.findByRole('tab', { name: /pipeline/i }));
  const summary = (await screen.findByText('Pipeline Summary: Renewal')).closest('.MuiPaper-root') as HTMLElement;
  expect(summary).toHaveTextContent('1Open Opportunities');
  expect(summary).toHaveTextContent('USD 4,000');
  expect(summary).not.toHaveTextContent('not in these totals');
});
