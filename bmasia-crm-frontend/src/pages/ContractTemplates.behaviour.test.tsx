import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ContractTemplates from './ContractTemplates';
import ApiService from '../services/api';

jest.mock('../services/authService', () => ({ __esModule: true, default: {}, authApi: {} }));
jest.mock('../services/api', () => ({ __esModule: true, default: { getContractTemplates: jest.fn(), createContractTemplate: jest.fn(), updateContractTemplate: jest.fn() } }));

// Invented data.
const api = ApiService as any;
const template = { id: 't-1', name: 'Group agreement', template_type: 'preamble', pdf_format: 'corporate_master', version: '2.0', content: 'Hello ', is_active: true, updated_at: '2026-03-04T03:00:00Z' };
beforeEach(() => {
  jest.spyOn(console, 'error').mockImplementation(() => {});
  Object.values(api).forEach((fn: any) => fn.mockReset().mockResolvedValue({}));
  api.getContractTemplates.mockResolvedValue({ count: 1, results: [template] });
});
const show = () => render(<MemoryRouter><ContractTemplates /></MemoryRouter>);

test('a copy keeps the PDF layout', async () => {
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Actions for Group agreement' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Duplicate' }));
  await waitFor(() => expect(api.createContractTemplate).toHaveBeenCalledWith(expect.objectContaining({ name: 'Group agreement (Copy)', pdf_format: 'corporate_master', content: 'Hello ' })));
});

test('a click puts the variable at the cursor, and a refused save says why', async () => {
  api.updateContractTemplate.mockRejectedValue({ response: { status: 400, data: { name: ['This name is taken.'] } } });
  show();
  fireEvent.click(await screen.findByText('Group agreement'));
  const dialog = await screen.findByRole('dialog', { name: 'Edit contract template' });
  (within(dialog).getByLabelText(/^Text/) as HTMLTextAreaElement).setSelectionRange(6, 6);
  fireEvent.click(within(dialog).getByRole('button', { name: 'Contact name' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.updateContractTemplate).toHaveBeenCalledWith('t-1', expect.objectContaining({ content: 'Hello {{contact_name}}' })));
  expect(await within(dialog).findByText(/This name is taken/)).toBeInTheDocument();
});
