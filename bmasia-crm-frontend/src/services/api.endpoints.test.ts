import ApiService from './api';
import { authApi } from './authService';

jest.mock('./authService', () => ({ __esModule: true, authApi: { get: jest.fn(), post: jest.fn(), put: jest.fn(), patch: jest.fn() }, default: {} }));

const api = authApi as any;

// The server names these routes with underscores; with hyphens they answered 404.
test('contract and sequence requests use the addresses the server has', async () => {
  api.get.mockResolvedValue({ data: [] });
  await ApiService.getMasterAgreements();
  await ApiService.getParticipationAgreements('ct-1');
  await ApiService.downloadStandardTerms('ct-1');
  await ApiService.getSequenceStepExecutions({ enrollment: 'e-1' });
  expect(api.get.mock.calls.map((call: any[]) => call[0])).toEqual([
    '/contracts/master_agreements/',
    '/contracts/ct-1/participation_agreements/',
    '/contracts/ct-1/standard_terms/',
    '/sequence-executions/',
  ]);
});

// A PUT needs every required field, so the server refused these: a moved task or an archived automation was never saved.
test('changing one field of a task or an email automation sends a partial update', async () => {
  api.patch.mockResolvedValue({ data: {} });
  await ApiService.updateTask('t-1', { status: 'Done' });
  await ApiService.updateEmailSequence('s-1', { status: 'archived' });
  expect(api.patch.mock.calls).toEqual([['/tasks/t-1/', { status: 'Done' }], ['/email-sequences/s-1/', { status: 'archived' }]]);
  expect(api.put).not.toHaveBeenCalled();
});

test('a copied email automation gets its emails too', async () => {
  const step = { id: 'st-1', step_number: 1, name: 'Hello', email_template: 't-1', delay_days: 3, is_active: true };
  api.get.mockResolvedValue({ data: { id: 's-1', name: 'Welcome', description: '', steps: [step] } });
  api.post.mockReset().mockResolvedValue({ data: { id: 's-2' } });
  await ApiService.duplicateEmailSequence('s-1');
  expect(api.post.mock.calls).toEqual([
    ['/email-sequences/', { name: 'Welcome (Copy)', description: '', status: 'paused' }],
    ['/sequence-steps/', { sequence: 's-2', step_number: 1, name: 'Hello', email_template: 't-1', delay_days: 3, is_active: true }],
  ]);
});
