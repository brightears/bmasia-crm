import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import CaseRouting from './CaseRouting';
import TicketCaseCard from '../components/TicketCaseCard';
import { buildNavGroups, useCaseRoutingAvailable } from '../components/navigation';
import ApiService from '../services/api';
import { TicketCase } from '../types';

jest.mock('../services/api', () => {
  const names = ['getCaseRoutingStatus', 'getCaseRoutingRules', 'saveCaseRoutingRule', 'getCaseQuietDays', 'addCaseQuietDay',
    'deleteCaseQuietDay', 'getUsers', 'getCompaniesSimple'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const rule = {
  id: 'r-1', name: 'Technical', topic: 'technical', topic_label: 'Technical', company: null, company_name: null, agent: null, agent_name: null,
  person: 'u-1', person_name: 'Ann Test', team: '', tell_person: true, is_active: true, note: '',
};

beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset());
  api.getCaseRoutingStatus.mockResolvedValue({
    routing_enabled: false, notifications_enabled: false, problems: ['Add a rule for unclear cases.'],
    agents: [{ value: 'u-2', label: 'Music agent' }],
    topics: [{ value: 'technical', label: 'Technical' }, { value: 'unclear', label: 'Unclear' }],
  });
  api.getCaseRoutingRules.mockResolvedValue([rule]);
  api.getCaseQuietDays.mockResolvedValue([{ id: 1, date: '2026-12-31', name: 'Year end' }]);
  api.getUsers.mockResolvedValue({ results: [{ id: 'u-1', username: 'ann', first_name: 'Ann', last_name: 'Test' }] });
  api.getCompaniesSimple.mockResolvedValue([]);
});

test('shows the switches, what is missing, the rules and the quiet days', async () => {
  render(<CaseRouting />);
  expect(await screen.findByText(/Opening cases is switched off/)).toBeInTheDocument();
  expect(screen.getByText('Add a rule for unclear cases.')).toBeInTheDocument();
  expect(screen.getByText('Ann Test')).toBeInTheDocument();
  expect(screen.getByText(/31 Dec 2026 · Year end/)).toBeInTheDocument();
});

test('adds a rule and shows the reason when the server refuses it', async () => {
  api.saveCaseRoutingRule.mockRejectedValueOnce({ response: { status: 400, data: { person: ['Unclear cases need a person.'] } } }).mockResolvedValueOnce({});
  render(<CaseRouting />);
  await screen.findByText('Ann Test');
  fireEvent.click(screen.getByRole('button', { name: 'Add rule' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByRole('textbox', { name: /Name/ }), { target: { value: 'Unclear' } });
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: 'Topic' }));
  fireEvent.click(await screen.findByRole('option', { name: 'Unclear' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  expect(await within(dialog).findByText(/Unclear cases need a person/)).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.saveCaseRoutingRule).toHaveBeenLastCalledWith(null, expect.objectContaining({ name: 'Unclear', topic: 'unclear', company: null })));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});

test('after a failed load there is no empty list and no Add rule, until it loads', async () => {
  api.getCaseRoutingRules.mockRejectedValueOnce({ response: { status: 500 } });
  render(<CaseRouting />);
  const again = await screen.findByRole('button', { name: 'Try again' });
  expect(screen.queryByText('No rules yet')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add rule' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add day' })).not.toBeInTheDocument();
  fireEvent.click(again);
  expect(await screen.findByText('Ann Test')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Add rule' })).toBeInTheDocument();
});

test('only agent accounts are offered as the agent', async () => {
  render(<CaseRouting />);
  await screen.findByText('Ann Test');
  fireEvent.click(screen.getByRole('button', { name: 'Add rule' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: 'Agent' }));
  expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual(['None', 'Music agent']);
});

test('a company rule says that it covers the companies below, and where its team comes from', async () => {
  api.getCaseRoutingRules.mockResolvedValue([rule, { ...rule, id: 'r-2', name: 'Group', topic: '', company: 'c-1', company_name: 'Example Group' }]);
  render(<CaseRouting />);
  expect(await screen.findByText('Example Group and the companies below it · All topics')).toBeInTheDocument();
  const [first, second] = screen.getAllByRole('button', { name: /^Edit/ });
  fireEvent.click(first);
  expect(await screen.findByRole('combobox', { name: 'Team on the ticket' })).toHaveTextContent('Same as the case’s topic');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  fireEvent.click(second);
  expect(await screen.findByRole('combobox', { name: 'Team on the ticket' })).toHaveTextContent('Same as the holder’s role');
});

// As in the app: the wrapper asks, and the menu below it is built without being told the answer.
const Menu = () => <p>{buildNavGroups(0).some((g) => g.items.some((i) => i.path === '/case-routing')) ? 'shown' : 'hidden'}</p>;
const Probe = ({ ask }: { ask: boolean }) => {
  useCaseRoutingAvailable(ask, api.getCaseRoutingStatus);
  return <Menu />;
};

test('the menu entry waits for the server to report the feature', async () => {
  const { unmount } = render(<Probe ask />);
  expect(screen.getByText('hidden')).toBeInTheDocument();
  expect(await screen.findByText('shown')).toBeInTheDocument();
  unmount();
  api.getCaseRoutingStatus.mockRejectedValue({ response: { status: 404 } });
  render(<Probe ask />);
  await waitFor(() => expect(api.getCaseRoutingStatus).toHaveBeenCalledTimes(2));
  expect(screen.getByText('hidden')).toBeInTheDocument();
});

test('an account that may not open the page does not ask', () => {
  render(<Probe ask={false} />);
  expect(api.getCaseRoutingStatus).not.toHaveBeenCalled();
  expect(screen.getByText('hidden')).toBeInTheDocument();
});

const item: TicketCase = {
  topic: 'technical', topic_label: 'Technical', agent: 'u-2', agent_name: 'Music agent', person: 'u-1', person_name: 'Ann Test',
  reason: 'Rule “Group”: all cases for Example Group.', assigned_at: '2026-12-07T03:00:00Z',
  told: { state: 'told', at: '2026-12-07T04:00:00Z', reminded_at: null }, evidence_count: 1, previous_ticket: null,
  evidence: [{
    id: 'e-1', source: 'Email', source_ref: 'm-1', source_url: 'https://mail.example/1', quote: '<b>No music</b>', summary: 'Lobby is silent',
    occurred_at: null, recorded_by: 'reader', created_at: '2026-12-07T03:00:00Z',
  }],
};
const card = (value: TicketCase) => render(<MemoryRouter><TicketCaseCard item={value} /></MemoryRouter>);

test('the case card says who holds it, why, who was told and what it is based on', () => {
  card(item);
  expect(screen.getByText('Music agent (AI agent)')).toBeInTheDocument();
  expect(screen.getByText('Ann Test is the person behind it')).toBeInTheDocument();
  expect(screen.getByText(/Rule “Group”/)).toBeInTheDocument();
  expect(screen.getByText(/Ann Test was told by email 7 Dec 2026/)).toBeInTheDocument();
  expect(screen.getByText('“<b>No music</b>”')).toBeInTheDocument(); // text, not markup
  expect(screen.getByRole('link', { name: 'Open the source' })).toHaveAttribute('rel', 'noopener noreferrer');
});

test('a case that waits says so without promising a time, and a missing link address is named', () => {
  const { unmount } = card({ ...item, told: { state: 'waiting', at: null, reminded_at: null } });
  expect(screen.getByText(/Ann Test has not been told yet. The email is waiting to go out/)).toBeInTheDocument();
  unmount();
  card({ ...item, told: { state: 'no_link', at: null, reminded_at: null } });
  expect(screen.getByText(/address of the CRM website/)).toBeInTheDocument();
});

test('a source that is not a web address is not a link', () => {
  // eslint-disable-next-line no-script-url
  card({ ...item, told: { ...item.told, state: 'off' }, evidence: [{ ...item.evidence![0], source_url: 'javascript:alert(1)' }] });
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
  expect(screen.getByText(/has not been told. Emails about cases are switched off/)).toBeInTheDocument();
});
