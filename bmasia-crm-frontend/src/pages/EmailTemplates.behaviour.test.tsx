import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import EmailTemplates from './EmailTemplates';
import ApiService from '../services/api';

jest.mock('../components/RichTextEditor', () => ({ __esModule: true, default: () => null }));
jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => {
  const names = ['getEmailTemplates', 'createEmailTemplate', 'updateEmailTemplate', 'deleteEmailTemplate', 'duplicateEmailTemplate', 'bulkOperateEmailTemplates', 'getTemplateVariables', 'previewEmailTemplate'];
  return { __esModule: true, default: Object.fromEntries(names.map((name) => [name, jest.fn()])) };
});

// Invented data.
const api = ApiService as any;
const template = (extra = {}) => ({
  id: 't-1', name: 'Reminder', template_type: 'renewal_30_days', language: 'en', subject: 'Your contract', body_html: '<p>Hello</p>', is_active: true, department: '', notes: '', campaigns_using: 0, ...extra,
});
const styled = '<div style="padding: 20px"><p>Hello {{contact_name}}</p></div>';
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset().mockResolvedValue({}));
  api.getTemplateVariables.mockResolvedValue([{ name: 'contract_number', description: 'Contract number' }]);
  api.getEmailTemplates.mockResolvedValue({ count: 2, results: [template(), template({ id: 't-2', name: 'Songkran', template_type: 'seasonal_songkran', campaigns_using: 2, is_active: false, body_html: styled })] });
});
const show = (path = '/email-templates') => render(<MemoryRouter initialEntries={[path]}><EmailTemplates /></MemoryRouter>);

test('a template with its own layout keeps it, and a variable is put at the cursor', async () => {
  show();
  fireEvent.click(await screen.findByText('Songkran', { selector: 'p' }));
  const dialog = await screen.findByRole('dialog', { name: 'Edit email template' });
  const body = within(dialog).getByLabelText(/Email \(HTML\)/) as HTMLTextAreaElement;
  expect(body).toHaveValue(styled);
  body.setSelectionRange(styled.length, styled.length);
  fireEvent.click(await within(dialog).findByRole('button', { name: 'Contract number' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateEmailTemplate).toHaveBeenCalledWith('t-2', expect.objectContaining({ body_html: `${styled}{{contract_number}}` })));
});

test('Duplicate opens a new template with the text, and types that are taken cannot be chosen', async () => {
  api.duplicateEmailTemplate.mockResolvedValue({ name: 'Songkran (Copy)', subject: 'Hi', body_html: styled, language: 'th', is_active: false });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Actions for Songkran' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Duplicate' }));
  const dialog = await screen.findByRole('dialog', { name: 'New email template' });
  expect(within(dialog).getByLabelText(/^Name/)).toHaveValue('Songkran (Copy)');
  fireEvent.mouseDown(within(dialog).getByRole('combobox', { name: /Type/ }));
  expect(await screen.findByRole('option', { name: 'Songkran (has a template)' })).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(screen.getByRole('option', { name: 'Loy Krathong' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.createEmailTemplate).toHaveBeenCalledWith(expect.objectContaining({ name: 'Songkran (Copy)', template_type: 'seasonal_loy_krathong', body_html: styled })));
  expect(api.updateEmailTemplate).not.toHaveBeenCalled();
});

test('filters come from the address', async () => {
  show('/email-templates?usage=used');
  expect(await screen.findByText('Songkran', { selector: 'p' })).toBeInTheDocument();
  expect(screen.queryByText('Reminder')).not.toBeInTheDocument();
});

test('selected templates are made inactive together', async () => {
  show();
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select Reminder' }));
  fireEvent.click(screen.getByRole('button', { name: 'Make Inactive' }));
  await waitFor(() => expect(api.bulkOperateEmailTemplates).toHaveBeenCalledWith('deactivate', ['t-1']));
});
