import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import CampaignCreate from './CampaignCreate';
import CampaignDetail from './CampaignDetail';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getCampaign', 'createCampaign', 'updateCampaign', 'sendCampaign', 'scheduleCampaign', 'getContacts', 'getEmailTemplates'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const recipient = { id: 'r-1', contact: 'ct-1', contact_name: 'Anna Test', contact_email: 'anna@example.com', contact_company: 'Test Resort', status: 'pending', status_display: 'Pending', error_message: '' };
const campaign = {
  id: 'cm-1', name: 'Songkran', subject: 'Music for Songkran', campaign_type: 'seasonal', campaign_type_display: 'Seasonal', status: 'draft', status_display: 'Draft',
  target_audience: { custom_body: 'Hello', segment: 'keep' }, template: null, recipients: [recipient], recipients_count: 1, scheduled_send_date: null, actual_send_date: null,
  created_at: '2026-03-04T03:00:00Z', total_sent: 0, total_opened: 0, total_clicked: 0, total_bounced: 0, total_unsubscribed: 0, open_rate: 0, click_rate: 0,
};
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset().mockResolvedValue({}));
  api.getCampaign.mockResolvedValue(campaign);
  api.getEmailTemplates.mockResolvedValue({ results: [] });
});
const show = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/campaigns/new" element={<CampaignCreate />} />
      <Route path="/campaigns/:id" element={<CampaignDetail />} />
    </Routes>
  </MemoryRouter>
);

test('sending asks first and says when every email failed', async () => {
  api.sendCampaign.mockResolvedValue({ sent_count: 0, failed_count: 1 });
  show('/campaigns/cm-1');
  fireEvent.click(await screen.findByRole('button', { name: 'Send Now' }));
  expect(api.sendCampaign).not.toHaveBeenCalled();
  const dialog = await screen.findByRole('dialog', { name: 'Send this email to 1 contact?' });
  api.getCampaign.mockResolvedValue({ ...campaign, status: 'sent', status_display: 'Sent', recipients: [{ ...recipient, status: 'failed', status_display: 'Failed', error_message: 'Mail server refused' }] });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Send Now' }));
  expect(await screen.findByText('0 sent, 1 failed')).toBeInTheDocument();
  expect(screen.getByText(/This campaign reached nobody/)).toBeInTheDocument();
  expect(screen.getByText('Mail server refused')).toBeInTheDocument();
});

test('the send date goes to the server with its time zone, and a past date is refused here', async () => {
  show('/campaigns/cm-1');
  fireEvent.click(await screen.findByRole('button', { name: 'Schedule' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('Send Date'), { target: { value: '2020-01-01T10:00' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Schedule' }));
  expect(within(dialog).getByText('Choose a date and time in the future.')).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText('Send Date'), { target: { value: '2099-01-01T10:00' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Schedule' }));
  await waitFor(() => expect(api.scheduleCampaign).toHaveBeenCalledWith('cm-1', new Date('2099-01-01T10:00').toISOString()));
});

test('Edit changes the text and keeps the rest of the audience settings', async () => {
  show('/campaigns/cm-1');
  fireEvent.click(await screen.findByRole('button', { name: 'More actions' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Edit' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.change(within(dialog).getByLabelText('Text'), { target: { value: 'Hello again' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateCampaign).toHaveBeenCalledWith('cm-1', {
    name: 'Songkran', subject: 'Music for Songkran', target_audience: { custom_body: 'Hello again', segment: 'keep' },
  }));
});

test('a new campaign is saved as a draft, adding a search result keeps earlier choices, and opted-out contacts are left out', async () => {
  const contact = (n: number, extra = {}) => ({ id: `ct-${n}`, name: `Person ${n}`, email: `p${n}@example.com`, company_name: `Company ${n}`, ...extra });
  api.getContacts.mockResolvedValue({ count: 4, results: [contact(1), contact(2), contact(3, { receives_seasonal_emails: false }), contact(4, { email: null })] });
  api.createCampaign.mockResolvedValue({ id: 'cm-1' });
  show('/campaigns/new');
  fireEvent.change(await screen.findByLabelText(/Campaign Name/), { target: { value: 'Songkran' } });
  fireEvent.mouseDown(screen.getByRole('combobox', { name: /Type/ }));
  fireEvent.click(await screen.findByRole('option', { name: 'Seasonal' }));
  fireEvent.change(screen.getByLabelText(/Subject/), { target: { value: 'Hi' } });
  fireEvent.change(screen.getByLabelText(/^Text/), { target: { value: 'Hello' } });
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));

  const search = await screen.findByLabelText('Search contacts');
  ['Person 1', 'Person 2', 'Person 3'].forEach((value) => {
    fireEvent.change(search, { target: { value } });
    fireEvent.click(screen.getByRole('button', { name: /Add These/ }));
  });
  expect(screen.getByRole('status')).toHaveTextContent('2 of 4 contacts chosen');
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }));
  await waitFor(() => expect(api.createCampaign).toHaveBeenCalledWith(expect.objectContaining({
    campaign_type: 'seasonal', send_immediately: false, scheduled_send_date: null, contact_ids: ['ct-1', 'ct-2'],
  })));
});
