// Shared by calendarDates.<zone>.test.tsx: a calendar date in a form is loaded, shown and saved
// as the same date in every time zone.
import React from 'react';
import { act, fireEvent, render as renderPlain, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ActivityForm from './ActivityForm';
import ClientTechDetailForm from './ClientTechDetailForm';
import ContractDocuments from './ContractDocuments';
import ContractForm from './ContractForm';
import InvoiceForm from './InvoiceForm';
import OpportunityForm from './OpportunityForm';
import QuoteForm from './QuoteForm';
import TargetForm from './TargetForm';
import ApiService from '../services/api';

jest.mock('react-quill-new', () => ({ __esModule: true, default: () => null }));
jest.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: '1', first_name: 'A', last_name: 'B' } }) }));
jest.mock('./timeline/CompanyTimeline', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/api', () => {
  const fns: Record<string, jest.Mock> = {};
  return {
    __esModule: true,
    default: new Proxy(fns, { get: (target, name: string) => (target[name] = target[name] || jest.fn()) }),
  };
});

const api = ApiService as any;
const noop = () => {};
const render = (ui: React.ReactElement) => renderPlain(<MemoryRouter>{ui}</MemoryRouter>);

const company: any = { id: 'co-1', name: 'Test Resort', billing_entity: 'BMAsia Limited', country: 'Hong Kong' };
const line = { product_service: 'Music service', description: 'Lobby', quantity: 1, unit_price: 100, discount_percentage: 0, tax_rate: 0 };
const contract: any = {
  id: 'ct-1', company: 'co-1', company_name: 'Test Resort', contract_number: 'TEST-1', contract_type: 'Annual', status: 'Active',
  start_date: '2026-11-01', end_date: '2027-10-31', value: 100, discount_percentage: 0, tax_rate: 0, currency: 'USD',
  payment_terms: 'Net 30', line_items: [line], service_locations: [], contract_zones: [],
};
const invoice: any = {
  id: 'inv-1', invoice_number: 'TEST-INV', company: 'co-1', contract: null, status: 'Draft', issue_date: '2026-11-01',
  due_date: '2026-12-31', service_period_start: '2026-11-01', service_period_end: '2027-10-31', discount_amount: 0,
  currency: 'USD', billing_entity: '', payment_terms: 'Net 30',
  line_items: [{ ...line, total: 100, service_period_start: '2026-11-01', service_period_end: '2027-10-31' }],
};
const quote: any = {
  id: 'q-1', quote_number: 'TEST-Q', company: 'co-1', status: 'Draft', quote_type: 'New', valid_from: '2026-11-01',
  valid_until: '2026-12-01', currency: 'USD', terms_conditions: '', line_items: [{ ...line, line_total: 100 }],
};
const opportunity: any = {
  id: 'op-1', name: 'Test deal', company: 'co-1', owner: 'u-1', stage: 'Contacted', expected_value: 1, probability: 10,
  service_type: 'soundtrack', expected_close_date: '2026-11-01', follow_up_date: '2026-12-31',
};
const techDetail: any = {
  id: 'td-1', company: 'co-1', outlet_name: 'Lobby', install_date: '2026-11-01', commencement_date: '2026-12-01',
  activation_date: '2027-01-01', expiry_date: '2027-10-31',
};
const activity: any = {
  id: 'ac-1', opportunity: 'op-1', activity_type: 'Call', subject: 'Call back', date: '2026-10-01T03:00:00Z',
  next_action_date: '2026-11-01',
};

const label = (text: string) => new RegExp(`^${text.replace(/[()]/g, '\\$&')}`);
const dateInputs = (text: string) => screen.getAllByRole('group', { name: label(text) })
  .map(group => group.parentElement!.querySelector('input')!);
const typeDate = (text: string, value: string, index = 0) =>
  fireEvent.change(dateInputs(text)[index], { target: { value } });
const click = async (name: RegExp) => { fireEvent.click(await screen.findByRole('button', { name })); };
const settle = () => act(async () => { for (let i = 0; i < 5; i += 1) await Promise.resolve(); });

// The last argument of the one call that saves the record.
const saved = async (button: RegExp, method: string) => {
  await settle();
  await click(button);
  await waitFor(() => expect(api[method]).toHaveBeenCalledTimes(1));
  const call = api[method].mock.calls[0];
  return call[call.length - 1];
};

export const describeCalendarDates = (zone: string) => {
  beforeEach(() => {
    jest.spyOn(console, 'error').mockImplementation(noop);
    ['getCompaniesSimple', 'getMasterAgreements', 'getZonesByCompany', 'getContractDocuments'].forEach(
      name => api[name].mockResolvedValue([]));
    ['getContractTemplates', 'getQuotes', 'getUsers', 'getContacts', 'getOpportunities', 'getOpportunityActivities'].forEach(
      name => api[name].mockResolvedValue({ results: [] }));
    api.getCompaniesSimple.mockResolvedValue([company]);
    api.getNextInvoiceNumber.mockResolvedValue('TEST-INV-2');
    api.getContracts.mockResolvedValue({ results: [contract] });
    ['createInvoice', 'updateInvoice', 'createQuote', 'updateQuote', 'createContract', 'updateContract', 'createOpportunity',
      'updateOpportunity', 'createClientTechDetail', 'updateClientTechDetail', 'createOpportunityActivity',
      'updateOpportunityActivity', 'uploadContractDocument'].forEach(name => api[name].mockReset().mockResolvedValue({ id: 'x' }));
  });
  afterEach(() => { jest.useRealTimers(); });

  test(`runs in ${zone}`, () => {
    expect(new Intl.DateTimeFormat().resolvedOptions().timeZone).toBe(zone);
    const offset = { 'Asia/Bangkok': -420, UTC: 0, 'America/New_York': 300 }[zone];
    expect(new Date(2026, 11, 17).getTimezoneOffset()).toBe(offset);
  });

  describe('a stored date opened and saved unchanged', () => {
    test('invoice', async () => {
      render(<InvoiceForm open mode="edit" invoice={invoice} companies={[company]} onClose={noop} onSave={noop} />);
      expect(dateInputs('Issue Date')[0]).toHaveValue('11/01/2026');
      expect(dateInputs('Service Period Start')[0]).toHaveValue('11/01/2026');
      const data = await saved(/^Update Invoice/, 'updateInvoice');
      expect(data).toMatchObject({
        issue_date: '2026-11-01', due_date: '2026-12-31', service_period_start: '2026-11-01', service_period_end: '2027-10-31',
      });
      expect(data.line_items[0]).toMatchObject({ service_period_start: '2026-11-01', service_period_end: '2027-10-31' });
    });

    test('quote', async () => {
      render(<QuoteForm open mode="edit" quote={quote} companies={[company]} contacts={[]} opportunities={[]} onClose={noop} onSave={noop} />);
      expect(dateInputs('Valid From')[0]).toHaveValue('11/01/2026');
      expect(await saved(/^Update Quote/, 'updateQuote')).toMatchObject({ valid_from: '2026-11-01', valid_until: '2026-12-01' });
    });

    test('contract', async () => {
      render(<ContractForm open mode="edit" contract={contract} onClose={noop} onSave={noop} />);
      expect(dateInputs('Start Date')[0]).toHaveValue('11/01/2026');
      expect(await saved(/^Update Contract/, 'updateContract')).toMatchObject({ start_date: '2026-11-01', end_date: '2027-10-31' });
    });

    test('opportunity', async () => {
      render(<OpportunityForm open mode="edit" opportunity={opportunity} onClose={noop} onSave={noop} />);
      expect(dateInputs('Expected Close Date')[0]).toHaveValue('11/01/2026');
      expect(await saved(/^Update/, 'updateOpportunity')).toMatchObject({
        expected_close_date: '2026-11-01', follow_up_date: '2026-12-31',
      });
    });

    test('client technical detail', async () => {
      render(<ClientTechDetailForm open detail={techDetail} companies={[company]} onClose={noop} onSave={noop} />);
      expect(dateInputs('Install Date')[0]).toHaveValue('11/01/2026');
      expect(await saved(/^(Save|Update)/, 'updateClientTechDetail')).toMatchObject({
        install_date: '2026-11-01', commencement_date: '2026-12-01', activation_date: '2027-01-01', expiry_date: '2027-10-31',
      });
    });

    test('activity follow-up', async () => {
      render(<ActivityForm open mode="edit" activity={activity} opportunity={opportunity} onClose={noop} onSave={noop} />);
      expect(dateInputs('Follow-up Date')[0]).toHaveValue('11/01/2026');
      expect(await saved(/^(Save|Update)/, 'updateOpportunityActivity')).toMatchObject({
        next_action_date: '2026-11-01', date: '2026-10-01T03:00:00Z',
      });
    });
  });

  describe('a date typed into an empty field', () => {
    test('invoice service period, for the invoice and for a line', async () => {
      const empty = { service_period_start: null, service_period_end: null };
      render(<InvoiceForm open mode="edit" invoice={{ ...invoice, ...empty, line_items: [{ ...invoice.line_items[0], ...empty }] }}
        companies={[company]} onClose={noop} onSave={noop} />);
      typeDate('Service Period Start', '11/01/2026');
      typeDate('Service Period End', '10/31/2027');
      const [lineStart, lineEnd] = Array.from(document.querySelectorAll('table input'))
        .filter(input => (input as HTMLInputElement).value === '' && input.closest('.MuiPickersTextField-root')) as HTMLInputElement[];
      fireEvent.change(lineStart, { target: { value: '11/01/2026' } });
      fireEvent.change(lineEnd, { target: { value: '10/31/2027' } });
      const data = await saved(/^Update Invoice/, 'updateInvoice');
      const expected = { service_period_start: '2026-11-01', service_period_end: '2027-10-31' };
      expect(data).toMatchObject(expected);
      expect(data.line_items[0]).toMatchObject(expected);
    });

    test('contract start and end', async () => {
      render(<ContractForm open mode="edit" contract={{ ...contract, start_date: null, end_date: null }} onClose={noop} onSave={noop} />);
      typeDate('Start Date', '11/01/2026');
      expect(dateInputs('End Date')[0]).toHaveValue('11/01/2027'); // 12 months, as before
      typeDate('End Date', '10/31/2027');
      expect(await saved(/^Update Contract/, 'updateContract')).toMatchObject({ start_date: '2026-11-01', end_date: '2027-10-31' });
    });

    test('opportunity dates', async () => {
      render(<OpportunityForm open mode="edit" opportunity={{ ...opportunity, expected_close_date: null, follow_up_date: null }}
        onClose={noop} onSave={noop} />);
      typeDate('Expected Close Date', '11/01/2026');
      typeDate('Follow-up Date', '12/31/2026');
      expect(await saved(/^Update/, 'updateOpportunity')).toMatchObject({
        expected_close_date: '2026-11-01', follow_up_date: '2026-12-31',
      });
    });

    // While the year is typed the form stores and reads back the years 2, 20 and 202.
    test('opportunity date, with the year typed digit by digit', async () => {
      render(<OpportunityForm open mode="edit" opportunity={{ ...opportunity, expected_close_date: null }} onClose={noop} onSave={noop} />);
      ['0002', '0020', '0202', '2026'].forEach(year => {
        typeDate('Expected Close Date', `11/01/${year}`);
        expect(dateInputs('Expected Close Date')[0]).toHaveValue(`11/01/${year}`);
      });
      expect((await saved(/^Update/, 'updateOpportunity')).expected_close_date).toBe('2026-11-01');
    });

    test('client technical detail dates', async () => {
      render(<ClientTechDetailForm open detail={{ id: 'td-1', company: 'co-1', outlet_name: 'Lobby' } as any} companies={[company]}
        onClose={noop} onSave={noop} />);
      typeDate('Install Date', '11/01/2026');
      typeDate('Commencement Date', '12/01/2026');
      typeDate('Activation Date (SYB)', '01/01/2027');
      typeDate('Expiry Date', '10/31/2027');
      expect(await saved(/^(Save|Update)/, 'updateClientTechDetail')).toMatchObject({
        install_date: '2026-11-01', commencement_date: '2026-12-01', activation_date: '2027-01-01', expiry_date: '2027-10-31',
      });
    });

    test('activity follow-up date', async () => {
      render(<ActivityForm open mode="edit" activity={{ ...activity, next_action_date: undefined }} opportunity={opportunity}
        onClose={noop} onSave={noop} />);
      fireEvent.click(screen.getByLabelText('Next action required'));
      typeDate('Follow-up Date', '11/01/2026');
      expect((await saved(/^(Save|Update)/, 'updateOpportunityActivity')).next_action_date).toBe('2026-11-01');
    });

    test('quote validity', async () => {
      render(<QuoteForm open mode="edit" quote={quote} companies={[company]} contacts={[]} opportunities={[]} onClose={noop} onSave={noop} />);
      typeDate('Valid From', '');
      typeDate('Valid From', '11/05/2026');
      expect((await saved(/^Update Quote/, 'updateQuote')).valid_from).toBe('2026-11-05');
    });
  });

  // 05:30 on 17 December in Bangkok is still 16 December in UTC; 21:30 on 16 December in New York is already the 17th.
  describe.each([
    ['2026-12-16T22:30:00Z', { 'Asia/Bangkok': '2026-12-17', UTC: '2026-12-16', 'America/New_York': '2026-12-16' }[zone]!],
    ['2026-12-17T02:30:00Z', { 'Asia/Bangkok': '2026-12-17', UTC: '2026-12-17', 'America/New_York': '2026-12-16' }[zone]!],
  ])('a default of today at %s is %s', (now, today) => {
    const plus = (months: number, days: number) => {
      const [y, m, d] = today.split('-').map(Number);
      return new Date(Date.UTC(y, m - 1 + months, d + days)).toISOString().slice(0, 10);
    };
    beforeEach(() => { jest.useFakeTimers('modern').setSystemTime(new Date(now)); });

    test('new invoice', async () => {
      render(<InvoiceForm open mode="create" invoice={null} initialCompanyId="co-1" companies={[company]} onClose={noop} onSave={noop} />);
      await waitFor(() => expect(screen.getByLabelText(/^Invoice Number/)).toHaveValue('TEST-INV-2'));
      fireEvent.change(screen.getAllByPlaceholderText(/description/i)[0], { target: { value: 'Lobby' } });
      expect(await saved(/^Create Invoice/, 'createInvoice')).toMatchObject({ issue_date: today, due_date: plus(0, 30) });
    });

    test('new quote', async () => {
      render(<QuoteForm open mode="create" quote={{ company: 'co-1' } as any} companies={[company]} contacts={[]} opportunities={[]}
        onClose={noop} onSave={noop} />);
      await settle();
      expect(await saved(/^Create Quote/, 'createQuote')).toMatchObject({ valid_from: today, valid_until: plus(0, 30) });
    });

    test('signed contract document', async () => {
      render(<ContractDocuments contractId="ct-1" />);
      await settle();
      fireEvent.click((await screen.findAllByRole('button', { name: /upload/i }))[0]);
      fireEvent.change(document.querySelector('input[type=file]')!, { target: { files: [new File(['x'], 'signed.pdf')] } });
      fireEvent.click(screen.getByLabelText('Document is Signed'));
      await settle();
      const buttons = screen.getAllByRole('button', { name: /^upload/i });
      fireEvent.click(buttons[buttons.length - 1]);
      await waitFor(() => expect(api.uploadContractDocument).toHaveBeenCalledTimes(1));
      expect(api.uploadContractDocument.mock.calls[0][1].get('signed_date')).toBe(today);
    });

    test('new sales target', () => {
      render(<TargetForm open onClose={noop} onSave={noop} />);
      expect(screen.getByLabelText('Start Date')).toHaveValue(today);
      expect(screen.getByLabelText('End Date')).toHaveValue(plus(1, 0));
    });
  });

  test('an invoice started from a contract takes the contract dates as service period', async () => {
    render(<InvoiceForm open mode="create" invoice={null} initialCompanyId="co-1" initialContractId="ct-1" companies={[company]}
      onClose={noop} onSave={noop} />);
    await screen.findByDisplayValue('Lobby');
    await waitFor(() => expect(screen.getByLabelText(/^Invoice Number/)).toHaveValue('TEST-INV-2'));
    expect(await saved(/^Create Invoice/, 'createInvoice')).toMatchObject({
      service_period_start: '2026-11-01', service_period_end: '2027-10-31',
    });
  });

  test('a sales target keeps its start date and ends the day before the next period', () => {
    const onSave = jest.fn();
    render(<TargetForm open target={{ name: 'T', period_type: 'Monthly', period_start: '2026-10-01', period_end: '2026-10-31',
      target_type: 'Revenue', target_value: 5, currency: 'USD', team_target: true, team_name: 'Sales' } as any} onClose={noop} onSave={onSave} />);
    fireEvent.change(screen.getByLabelText('Start Date'), { target: { value: '2026-11-01' } });
    expect(screen.getByLabelText('End Date')).toHaveValue('2026-11-30');
    fireEvent.click(screen.getByRole('button', { name: /^(Save|Update|Create)/ }));
    expect(onSave.mock.calls[0][0].period_start.slice(0, 10)).toBe('2026-11-01');
    expect(onSave.mock.calls[0][0].period_end.slice(0, 10)).toBe('2026-11-30');
  });
};
